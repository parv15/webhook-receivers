// Package outbox builds alert texts, stores them in the outbox table and
// delivers them to a Slack compatible incoming webhook in the background.
package outbox

import (
	"bytes"
	"context"
	"database/sql"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"log"
	"net"
	"net/http"
	"strings"
	"time"

	"github.com/sentdm-examples/webhook-receivers/gin/internal/db"
)

const (
	pollInterval = 250 * time.Millisecond
	batchSize    = 10
	maxBackoffMS = 3600000
	maxReplyText = 200
)

// Alert is one message waiting to be delivered.
type Alert struct {
	Kind      string
	MessageID *string
	Text      string
}

func payloadString(payload map[string]any, key string) (string, bool) {
	value, ok := payload[key].(string)
	return value, ok
}

// mask keeps the first two and the last four characters of a phone number.
func mask(phone string) string {
	chars := []rune(phone)
	n := len(chars)
	if n <= 6 {
		return strings.Repeat("*", n)
	}
	return string(chars[:2]) + strings.Repeat("*", n-6) + string(chars[n-4:])
}

// MessageAlert describes a message that failed, was blocked or was filtered.
// kind is one of "failed", "blocked" and "filtered".
func MessageAlert(kind string, payload map[string]any) Alert {
	alert := Alert{Kind: kind}
	var text strings.Builder
	text.WriteString("Message " + kind)
	if id, ok := payloadString(payload, "message_id"); ok {
		alert.MessageID = &id
		text.WriteString(" (" + id + ")")
	}
	if phone, ok := payloadString(payload, "outbound_number"); ok {
		text.WriteString(" to " + mask(phone))
	}
	if channel, ok := payloadString(payload, "channel"); ok {
		if lower := strings.ToLower(channel); lower != "sent" && lower != "auto" {
			text.WriteString(" on " + channel)
		}
	}
	text.WriteString(".")
	code, _ := payloadString(payload, "reason_code")
	reason, _ := payloadString(payload, "reason")
	switch {
	case code != "" && reason != "":
		text.WriteString(" " + code + ": " + reason)
	case code != "":
		text.WriteString(" " + code)
	case reason != "":
		text.WriteString(" " + reason)
	}
	alert.Text = text.String()
	return alert
}

// ReplyAlert describes a patient reply. from is the sender number stored with the reply.
func ReplyAlert(from string, payload map[string]any) Alert {
	body := "(no text)"
	if text, ok := payloadString(payload, "text"); ok {
		body = text
		if chars := []rune(text); len(chars) > maxReplyText {
			body = string(chars[:maxReplyText]) + "..."
		}
	}
	alert := Alert{Kind: "reply", Text: "Reply from " + mask(from) + ": " + body}
	if id, ok := payloadString(payload, "message_id"); ok {
		alert.MessageID = &id
	}
	return alert
}

// OptOutAlert describes a change of consent for one phone number.
func OptOutAlert(phone string, optedOut bool, payload map[string]any) Alert {
	action := "opted back in"
	if optedOut {
		action = "opted out"
	}
	text := "Contact " + mask(phone) + " " + action
	if source, ok := payloadString(payload, "source"); ok {
		text += " (source " + source + ")"
	}
	return Alert{Kind: "opt_out", Text: text + "."}
}

// Enqueue stores the alert. Call it inside the delivery transaction so the event
// and its alert are saved together or not at all.
func Enqueue(ctx context.Context, tx db.Querier, eventID, now string, alert Alert) error {
	var messageID any
	if alert.MessageID != nil {
		messageID = *alert.MessageID
	}
	_, err := tx.ExecContext(ctx,
		`INSERT INTO outbox (event_id, kind, message_id, text, created_at, attempts, next_attempt_at)
		 VALUES (?, ?, ?, ?, ?, 0, ?) ON CONFLICT(event_id) DO NOTHING`,
		eventID, alert.Kind, messageID, alert.Text, now, now)
	return err
}

// Worker delivers due outbox rows one at a time.
type Worker struct {
	DB        *sql.DB
	URL       string
	Attempts  int
	BackoffMS int
	TimeoutMS int

	client *http.Client
}

type row struct {
	id       int64
	eventID  string
	text     string
	attempts int
}

// Run polls until ctx ends. A request that is in flight when ctx ends is
// aborted and its row stays claimed until the lease runs out.
func (w *Worker) Run(ctx context.Context) {
	w.client = &http.Client{
		Timeout: time.Duration(w.TimeoutMS) * time.Millisecond,
		// A redirect answer counts as a failure, so it is never followed.
		CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse },
	}
	ticker := time.NewTicker(pollInterval)
	defer ticker.Stop()
	for {
		select {
		case <-ctx.Done():
			return
		case <-ticker.C:
			w.poll(ctx)
		}
	}
}

func (w *Worker) poll(ctx context.Context) {
	rows, err := w.due(ctx)
	if err != nil {
		if ctx.Err() == nil {
			log.Printf("alert worker: cannot read the outbox: %v", err)
		}
		return
	}
	for _, r := range rows {
		if ctx.Err() != nil {
			return
		}
		w.deliver(ctx, r)
	}
}

func (w *Worker) due(ctx context.Context) ([]row, error) {
	result, err := w.DB.QueryContext(ctx,
		`SELECT id, event_id, text, attempts FROM outbox
		 WHERE sent_at IS NULL AND failed_at IS NULL AND next_attempt_at <= ? ORDER BY id LIMIT ?`,
		db.Stamp(time.Now()), batchSize)
	if err != nil {
		return nil, err
	}
	defer result.Close()
	var rows []row
	for result.Next() {
		var r row
		if err := result.Scan(&r.id, &r.eventID, &r.text, &r.attempts); err != nil {
			return nil, err
		}
		rows = append(rows, r)
	}
	return rows, result.Err()
}

func (w *Worker) deliver(ctx context.Context, r row) {
	now := time.Now()
	lease := now.Add(time.Duration(w.TimeoutMS)*time.Millisecond + time.Second)
	claim, err := w.DB.ExecContext(ctx,
		`UPDATE outbox SET attempts = attempts + 1, next_attempt_at = ?
		 WHERE id = ? AND sent_at IS NULL AND failed_at IS NULL AND next_attempt_at <= ?`,
		db.Stamp(lease), r.id, db.Stamp(now))
	if err != nil {
		if ctx.Err() == nil {
			log.Printf("alert worker: cannot claim event %s: %v", r.eventID, err)
		}
		return
	}
	if n, err := claim.RowsAffected(); err != nil || n != 1 {
		return
	}
	attempts := r.attempts + 1

	failure := w.post(ctx, r.text)
	if ctx.Err() != nil {
		return
	}
	// Shutdown must not cancel the bookkeeping of a request that already finished.
	save := context.WithoutCancel(ctx)
	if failure == "" {
		_, err = w.DB.ExecContext(save, "UPDATE outbox SET sent_at = ?, last_error = NULL WHERE id = ?", db.Stamp(time.Now()), r.id)
	} else if attempts >= w.Attempts {
		_, err = w.DB.ExecContext(save, "UPDATE outbox SET failed_at = ?, last_error = ? WHERE id = ?", db.Stamp(time.Now()), failure, r.id)
	} else {
		next := time.Now().Add(time.Duration(w.backoffMS(attempts)) * time.Millisecond)
		_, err = w.DB.ExecContext(save, "UPDATE outbox SET next_attempt_at = ?, last_error = ? WHERE id = ?", db.Stamp(next), failure, r.id)
	}
	if err != nil {
		log.Printf("alert worker: cannot save the result for event %s: %v", r.eventID, err)
		return
	}
	if failure != "" {
		log.Printf("Alert for event %s failed: %s.", r.eventID, failure)
	}
}

func (w *Worker) backoffMS(attempts int) int64 {
	wait := int64(w.BackoffMS)
	for i := 1; i < attempts && wait < maxBackoffMS; i++ {
		wait *= 2
	}
	return min(wait, maxBackoffMS)
}

// post returns "" on success, otherwise the text stored in last_error.
// It never includes the address, because the HTTP client's errors do.
func (w *Worker) post(ctx context.Context, text string) string {
	body, err := json.Marshal(map[string]string{"text": text})
	if err != nil {
		return "network error"
	}
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, w.URL, bytes.NewReader(body))
	if err != nil {
		return "network error"
	}
	req.Header.Set("Content-Type", "application/json")
	resp, err := w.client.Do(req)
	if err != nil {
		var netErr net.Error
		if errors.Is(err, context.DeadlineExceeded) || (errors.As(err, &netErr) && netErr.Timeout()) {
			return "timeout"
		}
		return "network error"
	}
	defer resp.Body.Close()
	_, _ = io.Copy(io.Discard, io.LimitReader(resp.Body, 1<<16))
	if resp.StatusCode < 200 || resp.StatusCode > 299 {
		return fmt.Sprintf("HTTP %d", resp.StatusCode)
	}
	return ""
}
