package verify

import (
	"crypto/hmac"
	"crypto/sha256"
	"encoding/base64"
	"strconv"
	"strings"
)

const ToleranceSeconds = 300

// TimestampInWindow reports whether the header holds an integer, and whether it is within the window.
func TimestampInWindow(header string, now int64) (valid bool, inRange bool) {
	ts, err := strconv.ParseInt(header, 10, 64)
	if err != nil {
		return false, false
	}
	delta := now - ts
	return true, delta >= -ToleranceSeconds && delta <= ToleranceSeconds
}

// Signature checks every space separated token of the header against the
// signature of "{id}.{timestamp}.{body}" computed over the raw body bytes.
func Signature(secret, id, timestamp string, body []byte, header string) bool {
	key, err := base64.StdEncoding.DecodeString(strings.TrimPrefix(secret, "whsec_"))
	if err != nil {
		return false
	}
	mac := hmac.New(sha256.New, key)
	mac.Write([]byte(id + "." + timestamp + "."))
	mac.Write(body)
	expected := []byte("v1," + base64.StdEncoding.EncodeToString(mac.Sum(nil)))
	matched := false
	for _, token := range strings.Fields(header) {
		if hmac.Equal([]byte(token), expected) {
			matched = true
		}
	}
	return matched
}
