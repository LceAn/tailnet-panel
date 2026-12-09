// Package webui exposes the panel's front end to the Go engine.
//
// The files live in tailnet_panel/web because the Python build ships them too —
// one copy of the SPA, two engines. go:embed can only reach into the declaring
// package's directory tree, which is why this file sits at the repository root
// rather than next to the Go code that uses it.
package webui

import (
	"embed"
	"io/fs"
)

//go:embed all:tailnet_panel/web
var files embed.FS

// FS returns the web directory as a file system rooted at the SPA.
func FS() fs.FS {
	sub, err := fs.Sub(files, "tailnet_panel/web")
	if err != nil {
		panic(err)
	}
	return sub
}
