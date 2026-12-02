package admin

import (
	"context"
	"crypto/sha256"
	"crypto/subtle"
	"database/sql"
	"encoding/json"
	"errors"
	"net/http"
	"sort"
	"strconv"
	"strings"
	"time"

	"github.com/gin-gonic/gin"
	"github.com/sentdm-examples/webhook-receivers/gin/internal/db"
	"github.com/sentdm-examples/webhook-receivers/gin/internal/handlers"
	"github.com/sentdm-examples/webhook-receivers/gin/internal/refused"
)

type API struct {
	DB            *sql.DB
	Token         string
	AlertsEnabled bool
	Refused       *refused.Buffer
}

func (a *API) Register(group *gin.RouterGroup) {
	group.Use(a.authorize)
	reads := []string{http.MethodGet, http.MethodHead}
	group.Match(reads, "/events", a.events)
	group.Match(reads, "/messages", a.messages)
	group.Match(reads, "/messages/:id", a.message)
	group.Match(reads, "/replies", a.replies)
	group.Match(reads, "/opt-outs", a.optOuts)
	group.Match(reads, "/stats", a.stats)
	group.Match(reads, "/attention", a.attention)
	group.POST("/attention/:id/resolve", a.resolve)
	group.Match(reads, "/refused", a.refused)
}

func (a *API) authorize(c *gin.Context) {
	if a.Token == "" {
		handlers.Fail(c, http.StatusForbidden, "admin_disabled", "The admin API is disabled because ADMIN_TOKEN is not set.")
		return
	}
	const scheme = "Bearer "
	header := c.GetHeader("Authorization")
	hasScheme := len(header) >= len(scheme) && strings.EqualFold(header[:len(scheme)], scheme)
	token := ""
	if hasScheme {
		token = header[len(scheme):]
	}
	got := sha256.Sum256([]byte(token))
	want := sha256.Sum256([]byte(a.Token))
	if !hasScheme || subtle.ConstantTimeCompare(got[:], want[:]) != 1 {
		handlers.Fail(c, http.StatusUnauthorized, "unauthorized", "A valid bearer token is required.")
	}
}

func invalidQuery(c *gin.Context) {
	handlers.Fail(c, http.StatusBadRequest, "invalid_query", "The query string is not valid.")
}

func internalError(c *gin.Context, err error) {
	_ = c.Error(err)
	handlers.Fail(c, http.StatusInternalServerError, "internal_error", "The request could not be completed.")
}

// param returns the only value of a query parameter and answers 400 itself when it is repeated.
func param(c *gin.Context, name string) (value string, present, ok bool) {
	values := c.QueryArray(name)
	switch len(values) {
	case 0:
		return "", false, true
	case 1:
		return values[0], true, true
	}
	invalidQuery(c)
	return "", false, false
}

func wholeNumber(raw string) (int64, bool) {
	for _, r := range raw {
		if r < '0' || r > '9' {
			return 0, false
		}
	}
	n, err := strconv.ParseInt(raw, 10, 64)
	return n, err == nil
}

func limitOf(c *gin.Context) (int, bool) {
	raw, present, ok := param(c, "limit")
	if !ok {
		return 0, false
	}
	if !present {
		return 50, true
	}
	n, valid := wholeNumber(raw)
	if !valid || n < 1 || n > 200 {
		invalidQuery(c)
		return 0, false
	}
	return int(n), true
}

type event struct {
	Seq              int64           `json:"seq"`
	ID               string          `json:"id"`
	Field            string          `json:"field"`
	Event            *string         `json:"event"`
	MessageID        *string         `json:"messageId"`
	Timestamp        string          `json:"timestamp"`
	ReceivedAt       string          `json:"receivedAt"`
	SignatureVersion int             `json:"signatureVersion"`
	Payload          json.RawMessage `json:"payload"`
}

const eventColumns = "seq, id, field, event, message_id, event_timestamp, received_at, signature_version, body"

func scanEvents(rows *sql.Rows) ([]event, error) {
	defer rows.Close()
	events := []event{}
	for rows.Next() {
		var e event
		var body string
		if err := rows.Scan(&e.Seq, &e.ID, &e.Field, &e.Event, &e.MessageID, &e.Timestamp, &e.ReceivedAt, &e.SignatureVersion, &body); err != nil {
			return nil, err
		}
		e.Payload = payloadOf(body)
		events = append(events, e)
	}
	return events, rows.Err()
}

func payloadOf(body string) json.RawMessage {
	var doc struct {
		Payload json.RawMessage `json:"payload"`
	}
	if json.Unmarshal([]byte(body), &doc) == nil && len(doc.Payload) > 0 && doc.Payload[0] == '{' {
		return doc.Payload
	}
	return json.RawMessage("{}")
}

func (a *API) events(c *gin.Context) {
	limit, ok := limitOf(c)
	if !ok {
		return
	}
	query := "SELECT " + eventColumns + " FROM events WHERE 1 = 1"
	args := []any{}
	raw, present, ok := param(c, "before")
	if !ok {
		return
	}
	if present {
		before, valid := wholeNumber(raw)
		if !valid {
			invalidQuery(c)
			return
		}
		query += " AND seq < ?"
		args = append(args, before)
	}
	for _, filter := range [][2]string{{"field", "field"}, {"messageId", "message_id"}} {
		value, present, ok := param(c, filter[0])
		if !ok {
			return
		}
		if present && value != "" {
			query += " AND " + filter[1] + " = ?"
			args = append(args, value)
		}
	}
	rows, err := a.DB.QueryContext(c.Request.Context(), query+" ORDER BY seq DESC LIMIT ?", append(args, limit)...)
	if err != nil {
		internalError(c, err)
		return
	}
	events, err := scanEvents(rows)
	if err != nil {
		internalError(c, err)
		return
	}
	var next any
	if len(events) == limit {
		next = events[len(events)-1].Seq
	}
	c.JSON(http.StatusOK, gin.H{"events": events, "nextBefore": next})
}

type message struct {
	MessageID    string  `json:"messageId"`
	Status       string  `json:"status"`
	Channel      *string `json:"channel"`
	TemplateName *string `json:"templateName"`
	ReasonCode   *string `json:"reasonCode"`
	Reason       *string `json:"reason"`
	ScheduledAt  *string `json:"scheduledAt"`
	LastEventAt  string  `json:"lastEventAt"`
	UpdatedAt    string  `json:"updatedAt"`
}

const messageColumns = "message_id, status, channel, template_name, reason_code, reason, scheduled_at, last_event_at, updated_at"

func (m *message) targets() []any {
	return []any{&m.MessageID, &m.Status, &m.Channel, &m.TemplateName, &m.ReasonCode, &m.Reason, &m.ScheduledAt, &m.LastEventAt, &m.UpdatedAt}
}

func (a *API) messages(c *gin.Context) {
	limit, ok := limitOf(c)
	if !ok {
		return
	}
	rows, err := a.DB.QueryContext(c.Request.Context(), "SELECT "+messageColumns+" FROM messages ORDER BY updated_at DESC, message_id LIMIT ?", limit)
	if err != nil {
		internalError(c, err)
		return
	}
	defer rows.Close()
	messages := []message{}
	for rows.Next() {
		var m message
		if err := rows.Scan(m.targets()...); err != nil {
			internalError(c, err)
			return
		}
		messages = append(messages, m)
	}
	if err := rows.Err(); err != nil {
		internalError(c, err)
		return
	}
	c.JSON(http.StatusOK, gin.H{"messages": messages})
}

func (a *API) message(c *gin.Context) {
	id := c.Param("id")
	var m message
	err := a.DB.QueryRowContext(c.Request.Context(), "SELECT "+messageColumns+" FROM messages WHERE message_id = ?", id).Scan(m.targets()...)
	if errors.Is(err, sql.ErrNoRows) {
		handlers.Fail(c, http.StatusNotFound, "not_found", "No message with that id.")
		return
	}
	if err != nil {
		internalError(c, err)
		return
	}
	rows, err := a.DB.QueryContext(c.Request.Context(), "SELECT "+eventColumns+" FROM events WHERE message_id = ? ORDER BY seq ASC", id)
	if err != nil {
		internalError(c, err)
		return
	}
	events, err := scanEvents(rows)
	if err != nil {
		internalError(c, err)
		return
	}
	c.JSON(http.StatusOK, gin.H{"message": m, "events": events})
}

func (a *API) replies(c *gin.Context) {
	limit, ok := limitOf(c)
	if !ok {
		return
	}
	type reply struct {
		MessageID         string  `json:"messageId"`
		From              string  `json:"from"`
		To                *string `json:"to"`
		Text              *string `json:"text"`
		Channel           *string `json:"channel"`
		ComplianceKeyword bool    `json:"complianceKeyword"`
		ReceivedAt        string  `json:"receivedAt"`
	}
	rows, err := a.DB.QueryContext(c.Request.Context(),
		"SELECT message_id, from_number, to_number, text, channel, compliance_keyword, received_at FROM replies ORDER BY received_at DESC, message_id LIMIT ?", limit)
	if err != nil {
		internalError(c, err)
		return
	}
	defer rows.Close()
	replies := []reply{}
	for rows.Next() {
		var r reply
		if err := rows.Scan(&r.MessageID, &r.From, &r.To, &r.Text, &r.Channel, &r.ComplianceKeyword, &r.ReceivedAt); err != nil {
			internalError(c, err)
			return
		}
		replies = append(replies, r)
	}
	if err := rows.Err(); err != nil {
		internalError(c, err)
		return
	}
	c.JSON(http.StatusOK, gin.H{"replies": replies})
}

func (a *API) optOuts(c *gin.Context) {
	limit, ok := limitOf(c)
	if !ok {
		return
	}
	type optOut struct {
		Phone    string  `json:"phone"`
		OptedOut bool    `json:"optedOut"`
		Source   *string `json:"source"`
		EventAt  string  `json:"eventAt"`
	}
	rows, err := a.DB.QueryContext(c.Request.Context(), "SELECT phone, opted_out, source, event_at FROM opt_outs ORDER BY event_at DESC, phone LIMIT ?", limit)
	if err != nil {
		internalError(c, err)
		return
	}
	defer rows.Close()
	optOuts := []optOut{}
	for rows.Next() {
		var o optOut
		if err := rows.Scan(&o.Phone, &o.OptedOut, &o.Source, &o.EventAt); err != nil {
			internalError(c, err)
			return
		}
		optOuts = append(optOuts, o)
	}
	if err := rows.Err(); err != nil {
		internalError(c, err)
		return
	}
	c.JSON(http.StatusOK, gin.H{"optOuts": optOuts})
}

func (a *API) stats(c *gin.Context) {
	ctx := c.Request.Context()
	counts := map[string]int{}
	for key, table := range map[string]string{"messages": "messages", "replies": "replies", "optOuts": "opt_outs"} {
		var n int
		if err := a.DB.QueryRowContext(ctx, "SELECT COUNT(*) FROM "+table).Scan(&n); err != nil {
			internalError(c, err)
			return
		}
		counts[key] = n
	}
	rows, err := a.DB.QueryContext(ctx, "SELECT field, COUNT(*) FROM events GROUP BY field")
	if err != nil {
		internalError(c, err)
		return
	}
	defer rows.Close()
	byField := map[string]int{}
	events := 0
	for rows.Next() {
		var field string
		var n int
		if err := rows.Scan(&field, &n); err != nil {
			internalError(c, err)
			return
		}
		byField[field] = n
		events += n
	}
	if err := rows.Err(); err != nil {
		internalError(c, err)
		return
	}
	c.JSON(http.StatusOK, gin.H{
		"events": events, "messages": counts["messages"], "replies": counts["replies"],
		"optOuts": counts["optOuts"], "byField": byField,
	})
}

type attentionItem struct {
	ID         string  `json:"id"`
	Kind       string  `json:"kind"`
	MessageID  string  `json:"messageId"`
	Status     *string `json:"status"`
	Channel    *string `json:"channel"`
	ReasonCode *string `json:"reasonCode"`
	Reason     *string `json:"reason"`
	Phone      *string `json:"phone"`
	Text       *string `json:"text"`
	At         string  `json:"at"`
}

const failedStatuses = "('FAILED', 'BLOCKED', 'FILTERED')"

// A newer failure event moves updated_at past resolved_at and reopens the message.
const openMessages = `FROM messages m WHERE m.status IN ` + failedStatuses + `
	AND NOT EXISTS (SELECT 1 FROM resolved r WHERE r.item_id = 'message:' || m.message_id AND r.resolved_at >= m.updated_at)`

const openReplies = `FROM replies p WHERE p.compliance_keyword = 0
	AND NOT EXISTS (SELECT 1 FROM resolved r WHERE r.item_id = 'reply:' || p.message_id)`

func (a *API) openMessageItems(ctx context.Context, limit int) ([]attentionItem, error) {
	rows, err := a.DB.QueryContext(ctx,
		"SELECT m.message_id, m.status, m.channel, m.reason_code, m.reason, m.updated_at "+openMessages+
			" ORDER BY m.updated_at DESC, m.message_id LIMIT ?", limit)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	items := []attentionItem{}
	for rows.Next() {
		item := attentionItem{Kind: "message"}
		if err := rows.Scan(&item.MessageID, &item.Status, &item.Channel, &item.ReasonCode, &item.Reason, &item.At); err != nil {
			return nil, err
		}
		item.ID = "message:" + item.MessageID
		items = append(items, item)
	}
	if err := rows.Err(); err != nil {
		return nil, err
	}
	for i := range items {
		if items[i].Phone, err = a.latestOutboundNumber(ctx, items[i].MessageID); err != nil {
			return nil, err
		}
	}
	return items, nil
}

// latestOutboundNumber reads the stored bodies in Go because SQLite's JSON parser
// rejects some documents that encoding/json accepts.
func (a *API) latestOutboundNumber(ctx context.Context, messageID string) (*string, error) {
	rows, err := a.DB.QueryContext(ctx, "SELECT body FROM events WHERE message_id = ? ORDER BY seq DESC", messageID)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	for rows.Next() {
		var body string
		if err := rows.Scan(&body); err != nil {
			return nil, err
		}
		var doc struct {
			Payload struct {
				OutboundNumber any `json:"outbound_number"`
			} `json:"payload"`
		}
		if json.Unmarshal([]byte(body), &doc) != nil {
			continue
		}
		if phone, ok := doc.Payload.OutboundNumber.(string); ok {
			return &phone, nil
		}
	}
	return nil, rows.Err()
}

func (a *API) openReplyItems(ctx context.Context, limit int) ([]attentionItem, error) {
	rows, err := a.DB.QueryContext(ctx,
		"SELECT p.message_id, p.channel, p.from_number, p.text, p.received_at "+openReplies+
			" ORDER BY p.received_at DESC, p.message_id LIMIT ?", limit)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	items := []attentionItem{}
	for rows.Next() {
		item := attentionItem{Kind: "reply"}
		var phone string
		if err := rows.Scan(&item.MessageID, &item.Channel, &phone, &item.Text, &item.At); err != nil {
			return nil, err
		}
		item.ID = "reply:" + item.MessageID
		item.Phone = &phone
		items = append(items, item)
	}
	return items, rows.Err()
}

func (a *API) attention(c *gin.Context) {
	limit, ok := limitOf(c)
	if !ok {
		return
	}
	ctx := c.Request.Context()
	items, err := a.openMessageItems(ctx, limit)
	if err != nil {
		internalError(c, err)
		return
	}
	replies, err := a.openReplyItems(ctx, limit)
	if err != nil {
		internalError(c, err)
		return
	}
	items = append(items, replies...)
	sort.Slice(items, func(i, j int) bool {
		if items[i].At != items[j].At {
			return items[i].At > items[j].At
		}
		return items[i].ID < items[j].ID
	})
	if len(items) > limit {
		items = items[:limit]
	}

	var total, messageCount, replyCount int
	if err := a.DB.QueryRowContext(ctx, "SELECT COUNT(*) "+openMessages).Scan(&messageCount); err != nil {
		internalError(c, err)
		return
	}
	if err := a.DB.QueryRowContext(ctx, "SELECT COUNT(*) "+openReplies).Scan(&replyCount); err != nil {
		internalError(c, err)
		return
	}
	total = messageCount + replyCount

	var pending, sent, failed int
	err = a.DB.QueryRowContext(ctx,
		`SELECT COALESCE(SUM(sent_at IS NULL AND failed_at IS NULL), 0), COALESCE(SUM(sent_at IS NOT NULL), 0),
		        COALESCE(SUM(failed_at IS NOT NULL), 0) FROM outbox`).Scan(&pending, &sent, &failed)
	if err != nil {
		internalError(c, err)
		return
	}
	var lastError *string
	err = a.DB.QueryRowContext(ctx,
		"SELECT last_error FROM outbox WHERE last_error IS NOT NULL AND sent_at IS NULL ORDER BY id DESC LIMIT 1").Scan(&lastError)
	if err != nil && !errors.Is(err, sql.ErrNoRows) {
		internalError(c, err)
		return
	}
	c.JSON(http.StatusOK, gin.H{
		"items": items,
		"total": total,
		"outbox": gin.H{
			"enabled": a.AlertsEnabled, "pending": pending, "sent": sent, "failed": failed, "lastError": lastError,
		},
	})
}

func (a *API) resolve(c *gin.Context) {
	id := c.Param("id")
	ctx := c.Request.Context()
	var query, key string
	switch {
	case strings.HasPrefix(id, "message:"):
		query = "SELECT 1 FROM messages WHERE message_id = ? AND status IN " + failedStatuses
		key = strings.TrimPrefix(id, "message:")
	case strings.HasPrefix(id, "reply:"):
		query = "SELECT 1 FROM replies WHERE message_id = ? AND compliance_keyword = 0"
		key = strings.TrimPrefix(id, "reply:")
	default:
		handlers.Fail(c, http.StatusNotFound, "not_found", "No attention item with that id.")
		return
	}
	var exists int
	err := a.DB.QueryRowContext(ctx, query, key).Scan(&exists)
	if errors.Is(err, sql.ErrNoRows) {
		handlers.Fail(c, http.StatusNotFound, "not_found", "No attention item with that id.")
		return
	}
	if err != nil {
		internalError(c, err)
		return
	}
	now := db.Stamp(time.Now())
	_, err = a.DB.ExecContext(ctx,
		`INSERT INTO resolved (item_id, resolved_at) VALUES (?, ?)
		 ON CONFLICT(item_id) DO UPDATE SET resolved_at = excluded.resolved_at`, id, now)
	if err != nil {
		internalError(c, err)
		return
	}
	c.JSON(http.StatusOK, gin.H{"id": id, "resolvedAt": now})
}

func (a *API) refused(c *gin.Context) {
	c.JSON(http.StatusOK, gin.H{"refused": a.Refused.List()})
}
