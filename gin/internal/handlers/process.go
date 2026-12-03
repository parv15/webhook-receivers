package handlers

import (
	"context"
	"strings"

	"github.com/sentdm-examples/webhook-receivers/gin/internal/db"
	"github.com/sentdm-examples/webhook-receivers/gin/internal/outbox"
)

// Event is a verified delivery that has just been stored in the events table.
type Event struct {
	ID         string
	Field      string
	Name       string
	Named      bool
	Timestamp  string
	Time       string
	ReceivedAt string
	Payload    map[string]any
	// Alerts is true when ALERT_WEBHOOK_URL is set and events may queue an alert.
	Alerts bool
}

// Process is where your own logic goes. It runs inside the same SQLite
// transaction that stored the event. Returning an error rolls the event back and
// answers 500, so Sent retries it later.
func Process(ctx context.Context, tx db.Querier, e Event) error {
	var alert *outbox.Alert
	switch {
	case e.Field == "message" && e.Name == "message.received":
		queue, err := saveReply(ctx, tx, e)
		if err != nil {
			return err
		}
		if queue {
			from, _ := str(e.Payload, "inbound_number")
			a := outbox.ReplyAlert(from, e.Payload)
			alert = &a
		}
	case e.Field == "message":
		applied, err := projectMessage(ctx, tx, e)
		if err != nil {
			return err
		}
		if kind, ok := alertKinds[e.Name]; ok && applied {
			a := outbox.MessageAlert(kind, e.Payload)
			alert = &a
		}
	case e.Field == "contact" && (e.Name == "contact.opt_out" || e.Name == "contact.opt_in"):
		written, err := saveOptOut(ctx, tx, e)
		if err != nil {
			return err
		}
		if written {
			phone, _ := str(e.Payload, "from")
			optedOut, _ := e.Payload["opt_out"].(bool)
			a := outbox.OptOutAlert(phone, optedOut, e.Payload)
			alert = &a
		}
	}
	// Add your own side effects above this line. The alert is queued last so that
	// a failure anywhere in this function rolls the whole event back.
	if alert != nil && e.Alerts {
		return outbox.Enqueue(ctx, tx, e.ID, e.ReceivedAt, *alert)
	}
	return nil
}

// alertKinds maps the events that raise an alert to the outbox kind.
var alertKinds = map[string]string{
	"message.failed":   "failed",
	"message.blocked":  "blocked",
	"message.filtered": "filtered",
}

var statusRank = map[string]int{
	"QUEUED": 1, "SCHEDULED": 1, "ROUTED": 2, "SENT": 3,
	"FAILED": 4, "FILTERED": 4, "BLOCKED": 4, "CANCELLED": 4,
	"DELIVERED": 5, "READ": 6,
}

func rank(status string) int {
	if r, ok := statusRank[status]; ok {
		return r
	}
	return 1
}

func str(payload map[string]any, key string) (string, bool) {
	value, ok := payload[key].(string)
	return value, ok
}

func orNil(value string, ok bool) any {
	if ok {
		return value
	}
	return nil
}

// projectMessage reports whether the event changed the message row.
func projectMessage(ctx context.Context, tx db.Querier, e Event) (bool, error) {
	id, hasID := str(e.Payload, "message_id")
	raw, hasStatus := str(e.Payload, "message_status")
	if !hasID || !hasStatus {
		return false, nil
	}
	status := strings.ToUpper(raw)

	channel, hasChannel := str(e.Payload, "channel")
	if lower := strings.ToLower(channel); lower == "sent" || lower == "auto" {
		hasChannel = false
	}
	template, hasTemplate := str(e.Payload, "template_name")
	reasonCode, hasReasonCode := str(e.Payload, "reason_code")
	reason, hasReason := str(e.Payload, "reason")
	scheduled, hasScheduled := str(e.Payload, "scheduled_at")

	var current, lastEventAt string
	err := tx.QueryRowContext(ctx, "SELECT status, last_event_at FROM messages WHERE message_id = ?", id).Scan(&current, &lastEventAt)
	if err != nil && !isNoRows(err) {
		return false, err
	}
	if isNoRows(err) {
		_, err = tx.ExecContext(ctx,
			`INSERT INTO messages (message_id, status, channel, template_name, reason_code, reason, scheduled_at, last_event_at, updated_at)
			 VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)`,
			id, status, orNil(channel, hasChannel), orNil(template, hasTemplate), orNil(reasonCode, hasReasonCode),
			orNil(reason, hasReason), orNil(scheduled, hasScheduled), e.Time, e.ReceivedAt)
		return err == nil, err
	}

	if (current == "DELIVERED" || current == "READ") && !(status == "READ" && rank(status) > rank(current)) {
		return false, nil
	}
	if e.Time < lastEventAt || (e.Time == lastEventAt && rank(status) < rank(current)) {
		return false, nil
	}
	_, err = tx.ExecContext(ctx,
		`UPDATE messages SET status = ?, last_event_at = ?, updated_at = ?,
		   channel = COALESCE(?, channel), template_name = COALESCE(?, template_name),
		   reason_code = ?, reason = ?, scheduled_at = COALESCE(?, scheduled_at)
		 WHERE message_id = ?`,
		status, e.Time, e.ReceivedAt, orNil(channel, hasChannel), orNil(template, hasTemplate),
		orNil(reasonCode, hasReasonCode), orNil(reason, hasReason), orNil(scheduled, hasScheduled), id)
	return err == nil, err
}

var complianceKeywords = map[string]bool{
	"stop": true, "cancel": true, "unsubscribe": true, "quit": true, "end": true,
	"start": true, "unstop": true, "subscribe": true, "help": true, "info": true,
}

// saveReply reports whether a new reply row was stored that is not a compliance keyword.
func saveReply(ctx context.Context, tx db.Querier, e Event) (bool, error) {
	id, ok := str(e.Payload, "message_id")
	if !ok {
		return false, nil
	}
	from, hasFrom := str(e.Payload, "inbound_number")
	to, hasTo := str(e.Payload, "outbound_number")
	text, hasText := str(e.Payload, "text")
	channel, hasChannel := str(e.Payload, "channel")
	keyword := 0
	if complianceKeywords[strings.ToLower(strings.TrimSpace(text))] {
		keyword = 1
	}
	receivedAt := e.Time
	if value, ok := str(e.Payload, "received_at"); ok {
		receivedAt = eventTime(value, e.Time)
	}
	result, err := tx.ExecContext(ctx,
		`INSERT OR IGNORE INTO replies (message_id, from_number, to_number, text, channel, compliance_keyword, received_at)
		 VALUES (?, ?, ?, ?, ?, ?, ?)`,
		id, orNil(from, hasFrom), orNil(to, hasTo), orNil(text, hasText), orNil(channel, hasChannel), keyword, receivedAt)
	if err != nil {
		return false, err
	}
	inserted, err := result.RowsAffected()
	return inserted == 1 && keyword == 0, err
}

// saveOptOut reports whether the upsert wrote a row. An older event is ignored.
func saveOptOut(ctx context.Context, tx db.Querier, e Event) (bool, error) {
	phone, hasPhone := str(e.Payload, "from")
	optedOut, hasFlag := e.Payload["opt_out"].(bool)
	if !hasPhone || !hasFlag {
		return false, nil
	}
	source, hasSource := str(e.Payload, "source")
	result, err := tx.ExecContext(ctx,
		`INSERT INTO opt_outs (phone, opted_out, source, event_at) VALUES (?, ?, ?, ?)
		 ON CONFLICT(phone) DO UPDATE SET opted_out = excluded.opted_out, source = excluded.source, event_at = excluded.event_at
		 WHERE excluded.event_at >= opt_outs.event_at`,
		phone, optedOut, orNil(source, hasSource), e.Time)
	if err != nil {
		return false, err
	}
	written, err := result.RowsAffected()
	return written == 1, err
}
