package retention

import (
	"context"
	"database/sql"
	"log"
	"time"

	"github.com/sentdm-examples/webhook-receivers/gin/internal/db"
)

func Prune(ctx context.Context, database *sql.DB, days int) error {
	if days <= 0 {
		return nil
	}
	cutoff := db.Stamp(time.Now().Add(-time.Duration(days) * 24 * time.Hour))
	_, err := database.ExecContext(ctx, "DELETE FROM events WHERE received_at < ?", cutoff)
	return err
}

// Run prunes every hour until ctx ends. Call Prune once at startup first.
func Run(ctx context.Context, database *sql.DB, days int) {
	if days <= 0 {
		return
	}
	ticker := time.NewTicker(time.Hour)
	defer ticker.Stop()
	for {
		select {
		case <-ctx.Done():
			return
		case <-ticker.C:
			if err := Prune(ctx, database, days); err != nil {
				log.Printf("retention: %v", err)
			}
		}
	}
}
