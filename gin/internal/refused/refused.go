// Package refused keeps the last refused webhook deliveries in memory.
// It stores metadata only: never the body, a signature, the secret or a header value.
package refused

import "sync"

const capacity = 50

type Entry struct {
	At          string   `json:"at"`
	Code        string   `json:"code"`
	Status      int      `json:"status"`
	Check       string   `json:"check"`
	Version     int      `json:"version"`
	Headers     []string `json:"headers"`
	BodyBytes   *int     `json:"bodyBytes"`
	SkewSeconds *int64   `json:"skewSeconds"`
}

// checks maps the machine code of an answer to the name of the check that refused it.
var checks = map[string]string{
	"secret_not_configured":  "secret",
	"payload_too_large":      "size",
	"missing_headers":        "headers",
	"invalid_timestamp":      "timestamp",
	"timestamp_out_of_range": "timestamp",
	"signature_mismatch":     "signature",
	"invalid_payload":        "payload",
	"processing_failed":      "processing",
}

// Check returns the check name for a machine code.
func Check(code string) string { return checks[code] }

// Buffer is a ring buffer that is safe for concurrent use.
type Buffer struct {
	mu      sync.Mutex
	entries []Entry
}

func New() *Buffer { return &Buffer{} }

func (b *Buffer) Add(e Entry) {
	b.mu.Lock()
	defer b.mu.Unlock()
	if len(b.entries) == capacity {
		copy(b.entries, b.entries[1:])
		b.entries = b.entries[:capacity-1]
	}
	b.entries = append(b.entries, e)
}

// List returns the entries newest first.
func (b *Buffer) List() []Entry {
	b.mu.Lock()
	defer b.mu.Unlock()
	out := make([]Entry, len(b.entries))
	for i, e := range b.entries {
		out[len(b.entries)-1-i] = e
	}
	return out
}
