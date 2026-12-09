//go:build windows

package main

import (
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"syscall"
	"time"
	"unsafe"
)

const windowTitle = "Tailnet Panel (Go)"

var (
	kernel32          = syscall.NewLazyDLL("kernel32.dll")
	user32            = syscall.NewLazyDLL("user32.dll")
	procCreateMutex   = kernel32.NewProc("CreateMutexW")
	procEnumWindows   = user32.NewProc("EnumWindows")
	procGetTextLen    = user32.NewProc("GetWindowTextLengthW")
	procGetText       = user32.NewProc("GetWindowTextW")
	procIsVisible     = user32.NewProc("IsWindowVisible")
	procShowWindow    = user32.NewProc("ShowWindow")
	procSetForeground = user32.NewProc("SetForegroundWindow")
)

// singleInstance holds a named mutex for the life of the process. The handle is
// deliberately never closed: the kernel drops it when the last process exits.
func singleInstance() bool {
	name, _ := syscall.UTF16PtrFromString(`Local\TailnetPanelGo`)
	_, _, err := procCreateMutex.Call(0, 0, uintptr(unsafe.Pointer(name)))
	// CreateMutexW reports "already exists" through the last-error slot, which
	// syscall surfaces as the error of the call.
	if errno, ok := err.(syscall.Errno); ok && errno == 183 { // ERROR_ALREADY_EXISTS
		return false
	}
	return true
}

func findWindow(part string) uintptr {
	var found uintptr
	callback := syscall.NewCallback(func(hwnd uintptr, _ uintptr) uintptr {
		length, _, _ := procGetTextLen.Call(hwnd)
		if length == 0 {
			return 1
		}
		visible, _, _ := procIsVisible.Call(hwnd)
		if visible == 0 {
			return 1
		}
		buffer := make([]uint16, length+1)
		procGetText.Call(hwnd, uintptr(unsafe.Pointer(&buffer[0])), length+1)
		title := syscall.UTF16ToString(buffer)
		if strings.Contains(title, part) {
			found = hwnd
			return 0
		}
		return 1
	})
	procEnumWindows.Call(callback, 0)
	return found
}

// focusWindow waits briefly: the other instance may still be building its window
// when the second double-click lands.
func focusWindow(part string) bool {
	deadline := time.Now().Add(6 * time.Second)
	for time.Now().Before(deadline) {
		hwnd := findWindow(part)
		if hwnd == 0 && part != "Tailnet Panel" {
			// The SPA sets the window title to its own <title>, so the suffix in
			// our own string is not there to match. Fall back to the plain name.
			hwnd = findWindow("Tailnet Panel")
		}
		if hwnd != 0 {
			procShowWindow.Call(hwnd, 9) // SW_RESTORE
			procSetForeground.Call(hwnd)
			return true
		}
		time.Sleep(250 * time.Millisecond)
	}
	return false
}

func edgePath() string {
	candidates := []string{
		filepath.Join(os.Getenv("ProgramFiles(x86)"), "Microsoft", "Edge", "Application", "msedge.exe"),
		filepath.Join(os.Getenv("ProgramFiles"), "Microsoft", "Edge", "Application", "msedge.exe"),
	}
	for _, candidate := range candidates {
		if info, err := os.Stat(candidate); err == nil && !info.IsDir() {
			return candidate
		}
	}
	return ""
}

// openWindow reuses the same flags the Python build settled on: a private profile
// so the window is its own process, and component updates off so a blocked Edge
// updater cannot replace the page with "无法更新 Microsoft Edge".
func openWindow(url string) int {
	browser := edgePath()
	if browser == "" {
		openDefaultBrowser(url)
		waitForever()
		return 0
	}
	profile := filepath.Join(os.Getenv("APPDATA"), "TailnetPanel", "window-go")
	os.MkdirAll(profile, 0o755)
	command := exec.Command(browser,
		"--app="+url,
		"--user-data-dir="+profile,
		"--no-first-run",
		"--no-default-browser-check",
		"--disable-component-update",
		"--disable-background-networking",
		"--disable-features=msEdgeUpdate,msEdgeFirstRunExperience",
		"--disable-background-mode",
		"--window-size=1180,820",
	)
	if err := command.Start(); err != nil {
		openDefaultBrowser(url)
		waitForever()
		return 0
	}
	started := time.Now()
	err := command.Wait()
	if time.Since(started) < 2*time.Second {
		// Two second-exits mean Edge handed the URL to the instance that owns this
		// profile: the window exists but is not ours to wait on. Nobody would be
		// serving if we returned here.
		waitForever()
	}
	if err != nil {
		return 0
	}
	return 0
}

func openDefaultBrowser(url string) {
	exec.Command("rundll32", "url.dll,FileProtocolHandler", url).Start()
}

func waitForever() {
	select {}
}
