package handlers

import (
	"context"
	"database/sql"
	"encoding/json"
	"errors"
	"io"
	"log"
	"net/http"
	"regexp"
	"time"
	"unicode/utf8"

	"github.com/gin-gonic/gin"
	"github.com/parv15/webhook-receivers/gin/internal/db"
	"github.com/parv15/webhook-receivers/gin/internal/verify"
)

const (
	MaxBodyBytes = 1 << 20
	maxNesting   = 64
)

type Webhook struct {
	DB     *sql.DB
	Secret string
}

func (w *Webhook) Receive(c *gin.Context) {
	if w.Secret == "" {
		Fail(c, http.StatusServiceUnavailable, "secret_not_configured", "SENT_DM_WEBHOOK_SECRET is not set.")
		return
	}
	body, ok := readBody(c)
	if !ok {
		return
	}

	h := c.Request.Header
	version := 2
	signedID, dedupeID := h.Get("Webhook-Id"), h.Get("Webhook-Id")
	timestamp, signature := h.Get("Webhook-Timestamp"), h.Get("Webhook-Signature")
	if _, v2 := h["Webhook-Id"]; !v2 {
		version = 1
		signedID, dedupeID = h.Get("X-Webhook-Id"), h.Get("X-Webhook-Event-Id")
		timestamp, signature = h.Get("X-Webhook-Timestamp"), h.Get("X-Webhook-Signature")
	}
	if signedID == "" || dedupeID == "" || timestamp == "" || signature == "" {
		Fail(c, http.StatusBadRequest, "missing_headers", "Required webhook headers are missing.")
		return
	}

	valid, inRange := verify.TimestampInWindow(timestamp, time.Now().Unix())
	if !valid {
		Fail(c, http.StatusBadRequest, "invalid_timestamp", "The webhook timestamp is not an integer.")
		return
	}
	if !inRange {
		Fail(c, http.StatusUnauthorized, "timestamp_out_of_range", "The webhook timestamp is outside the allowed window.")
		return
	}
	if !verify.Signature(w.Secret, signedID, timestamp, body, signature) {
		Fail(c, http.StatusUnauthorized, "signature_mismatch", "The webhook signature does not match.")
		return
	}

	event, ok := parseEvent(body)
	if !ok {
		Fail(c, http.StatusBadRequest, "invalid_payload", "The body must be a JSON object with a string field.")
		return
	}
	event.ID = dedupeID
	event.ReceivedAt = db.Stamp(time.Now())
	event.Time = eventTime(event.Timestamp, event.ReceivedAt)

	ctx := context.WithoutCancel(c.Request.Context())
	duplicate := false
	err := db.Immediate(ctx, w.DB, func(tx db.Querier) error {
		inserted, err := insertEvent(ctx, tx, event, version, string(body))
		if err != nil {
			return err
		}
		if !inserted {
			duplicate = true
			return errDuplicate
		}
		return Process(ctx, tx, event)
	})
	switch {
	case duplicate:
		c.JSON(http.StatusOK, gin.H{"result": "duplicate", "eventId": dedupeID})
	case err != nil:
		log.Printf("webhook %s: %v", dedupeID, err)
		Fail(c, http.StatusInternalServerError, "processing_failed", "The event could not be processed. Try again later.")
	default:
		c.JSON(http.StatusOK, gin.H{"result": "processed", "eventId": dedupeID})
	}
}

var errDuplicate = errors.New("duplicate event")

func readBody(c *gin.Context) ([]byte, bool) {
	tooLarge := func() ([]byte, bool) {
		Fail(c, http.StatusRequestEntityTooLarge, "payload_too_large", "The body is larger than 1 MiB.")
		return nil, false
	}
	if c.Request.ContentLength > MaxBodyBytes {
		return tooLarge()
	}
	body, err := io.ReadAll(http.MaxBytesReader(c.Writer, c.Request.Body, MaxBodyBytes))
	if err != nil {
		var tooBig *http.MaxBytesError
		if errors.As(err, &tooBig) {
			return tooLarge()
		}
		Fail(c, http.StatusBadRequest, "invalid_payload", "The body could not be read.")
		return nil, false
	}
	return body, true
}

func nesting(value any) int {
	var children []any
	switch v := value.(type) {
	case map[string]any:
		for _, child := range v {
			children = append(children, child)
		}
	case []any:
		children = v
	default:
		return 0
	}
	deepest := 0
	for _, child := range children {
		deepest = max(deepest, nesting(child))
	}
	return 1 + deepest
}

func parseEvent(body []byte) (Event, bool) {
	var envelope map[string]any
	if !utf8.Valid(body) || json.Unmarshal(body, &envelope) != nil || envelope == nil || nesting(envelope) > maxNesting {
		return Event{}, false
	}
	field, ok := envelope["field"].(string)
	if !ok {
		return Event{}, false
	}
	event := Event{Field: field, Payload: map[string]any{}}
	event.Name, event.Named = envelope["event"].(string)
	event.Timestamp, _ = envelope["timestamp"].(string)
	if raw, present := envelope["payload"]; present {
		if event.Payload, ok = raw.(map[string]any); !ok {
			return Event{}, false
		}
	}
	return event, true
}

func insertEvent(ctx context.Context, tx db.Querier, e Event, version int, body string) (bool, error) {
	var name, messageID any
	if e.Named {
		name = e.Name
	}
	if id, ok := e.Payload["message_id"].(string); ok {
		messageID = id
	}
	result, err := tx.ExecContext(ctx,
		`INSERT INTO events (id, field, event, message_id, event_timestamp, received_at, signature_version, body)
		 VALUES (?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(id) DO NOTHING`,
		e.ID, e.Field, name, messageID, e.Time, e.ReceivedAt, version, body)
	if err != nil {
		return false, err
	}
	n, err := result.RowsAffected()
	return n > 0, err
}

var rfc3339 = regexp.MustCompile(`^\d{4}-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])T([01]\d|2[0-3]):[0-5]\d:[0-5]\d(\.\d+)?(Z|[+-]([01]\d|2[0-3]):[0-5]\d)$`)

func eventTime(value, fallback string) string {
	if !rfc3339.MatchString(value) {
		return fallback
	}
	t, err := time.Parse(time.RFC3339, value)
	if year := t.UTC().Year(); err != nil || year < 1 || year > 9999 {
		return fallback
	}
	return db.Stamp(t)
}

func isNoRows(err error) bool { return errors.Is(err, sql.ErrNoRows) }
