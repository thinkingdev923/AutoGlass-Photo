//go:build windows

package main

import (
    "fmt"
    "os"
    "os/exec"
    "path/filepath"
    "syscall"
    "unsafe"
)

func main() {
    executable, err := os.Executable()
    if err != nil { panic(err) }
    dir := filepath.Dir(executable)
    cmd := exec.Command(filepath.Join(dir,"runtime","python.exe"),"-B","-u","-X","faulthandler","-m","app")
    cmd.Dir = dir
    cmd.SysProcAttr = &syscall.SysProcAttr{CreationFlags:0x08000000}
    log, err := os.CreateTemp("", "PhotoSorter-startup-*.log")
    if err == nil {
        defer log.Close()
        cmd.Stdout, cmd.Stderr = log, log
    }
    if err := cmd.Run(); err != nil {
        msg := fmt.Sprintf("Photo Sorter could not start.\n%v",err)
        if _, exited := err.(*exec.ExitError); exited {
            msg = fmt.Sprintf("Photo Sorter closed unexpectedly.\n%v", err)
        }
        if log != nil { msg += "\nDiagnostic file: " + log.Name() }
        body,_ := syscall.UTF16PtrFromString(msg)
        title,_ := syscall.UTF16PtrFromString("Autoglass Photo Sorter")
        syscall.NewLazyDLL("user32.dll").NewProc("MessageBoxW").Call(0,uintptr(unsafe.Pointer(body)),uintptr(unsafe.Pointer(title)),16)
        os.Exit(1)
    }
    if log != nil { log.Close(); os.Remove(log.Name()) }
}
