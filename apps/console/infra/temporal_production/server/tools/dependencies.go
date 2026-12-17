//go:build tools

// This preserves the exact native schema-tool dependency closure in go.sum.
package tools

import _ "go.temporal.io/server/tools/sql"
