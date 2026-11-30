package handlers

import (
	"log"
	"net/http"
	"strings"
	"time"

	"github.com/gin-gonic/gin"
)

func SecurityHeaders(c *gin.Context) {
	c.Header("X-Content-Type-Options", "nosniff")
	if strings.HasPrefix(c.Request.URL.Path, "/api/") {
		c.Header("Cache-Control", "no-store")
	}
	c.Next()
}

func Recovery(c *gin.Context) {
	defer func() {
		if r := recover(); r != nil {
			log.Printf("panic: %v", r)
			Fail(c, http.StatusInternalServerError, "internal_error", "Something went wrong on the server.")
		}
	}()
	c.Next()
}

func Logger(c *gin.Context) {
	start := time.Now()
	c.Next()
	log.Printf("%s %s %d %s", c.Request.Method, c.Request.URL.Path, c.Writer.Status(), time.Since(start).Round(time.Microsecond))
}

func NotFound(c *gin.Context) {
	Fail(c, http.StatusNotFound, "not_found", "No such route.")
}

func MethodNotAllowed(c *gin.Context) {
	Fail(c, http.StatusMethodNotAllowed, "method_not_allowed", "That method is not allowed on this route.")
}
