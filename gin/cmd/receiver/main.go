package main

import (
	"context"
	"database/sql"
	"errors"
	"log"
	"net/http"
	"os"
	"os/signal"
	"syscall"
	"time"

	"github.com/gin-gonic/gin"
	"github.com/parv15/webhook-receivers/gin/internal/admin"
	"github.com/parv15/webhook-receivers/gin/internal/config"
	"github.com/parv15/webhook-receivers/gin/internal/db"
	"github.com/parv15/webhook-receivers/gin/internal/handlers"
	"github.com/parv15/webhook-receivers/gin/internal/retention"
)

func main() {
	cfg, err := config.Load()
	if err != nil {
		log.Fatal(err)
	}
	if cfg.WebhookSecret == "" {
		log.Print("SENT_DM_WEBHOOK_SECRET is not set. The webhook route answers 503 until you run the register command and restart.")
	}
	if cfg.AdminToken == "" {
		log.Print("ADMIN_TOKEN is not set. The admin API and the dashboard stay switched off.")
	}
	database, err := db.Open(cfg.DatabasePath)
	if err != nil {
		log.Fatalf("open database: %v", err)
	}
	defer database.Close()

	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer stop()
	if err := retention.Prune(ctx, database, cfg.RetentionDays); err != nil {
		log.Fatalf("retention: %v", err)
	}
	go retention.Run(ctx, database, cfg.RetentionDays)

	server := &http.Server{
		Addr:              ":" + cfg.Port,
		Handler:           newEngine(cfg, database),
		ReadHeaderTimeout: 10 * time.Second,
		ReadTimeout:       30 * time.Second,
		WriteTimeout:      30 * time.Second,
		IdleTimeout:       60 * time.Second,
	}
	go func() {
		<-ctx.Done()
		shutdown, cancel := context.WithTimeout(context.Background(), 10*time.Second)
		defer cancel()
		_ = server.Shutdown(shutdown)
	}()
	log.Printf("listening on %s", server.Addr)
	if err := server.ListenAndServe(); err != nil && !errors.Is(err, http.ErrServerClosed) {
		log.Fatal(err)
	}
}

func newEngine(cfg config.Config, database *sql.DB) *gin.Engine {
	gin.SetMode(gin.ReleaseMode)
	engine := gin.New()
	engine.RedirectTrailingSlash = false
	engine.RedirectFixedPath = false
	engine.HandleMethodNotAllowed = true
	engine.Use(handlers.Logger, handlers.Recovery, handlers.SecurityHeaders)
	engine.NoRoute(handlers.NotFound)
	engine.NoMethod(handlers.MethodNotAllowed)

	engine.GET("/healthz", func(c *gin.Context) { c.JSON(http.StatusOK, gin.H{"ok": true}) })
	engine.GET("/", func(c *gin.Context) {
		c.JSON(http.StatusOK, gin.H{"service": "webhook-receiver", "stack": "gin"})
	})
	webhook := &handlers.Webhook{DB: database, Secret: cfg.WebhookSecret}
	engine.POST("/webhooks/sent", webhook.Receive)
	(&admin.API{DB: database, Token: cfg.AdminToken}).Register(engine.Group("/api"))
	return engine
}
