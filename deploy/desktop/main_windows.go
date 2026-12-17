// FlowCI opens the bundled wizard without a console or a system Python.
package main

import (
	"archive/zip"
	"fmt"
	"io"
	"os"
	"os/exec"
	"path/filepath"
	"syscall"
	"unsafe"
)

func install() error {
	self, err := os.Executable()
	if err != nil {
		return err
	}
	z, err := zip.OpenReader(self)
	if err != nil {
		return err
	}
	defer z.Close()
	root, err := os.MkdirTemp("", "FlowCI-")
	if err != nil {
		return err
	}
	defer os.RemoveAll(root)
	for _, item := range z.File {
		if !filepath.IsLocal(item.Name) || !item.Mode().IsRegular() {
			return fmt.Errorf("Ошибка распаковки")
		}
		path := filepath.Join(root, item.Name)
		if err = os.MkdirAll(filepath.Dir(path), 0700); err != nil {
			return err
		}
		reader, err := item.Open()
		if err != nil {
			return err
		}
		out, err := os.OpenFile(path, os.O_CREATE|os.O_EXCL|os.O_WRONLY, 0600)
		if err != nil {
			reader.Close()
			return err
		}
		_, err = io.Copy(out, reader)
		reader.Close()
		closeErr := out.Close()
		if err != nil {
			return err
		}
		if closeErr != nil {
			return closeErr
		}
	}
	dir := filepath.Join(root, "FlowCI-setup")
	cmd := exec.Command(filepath.Join(dir, "runtime", "python.exe"), "-I", "-X", "utf8", filepath.Join(dir, "wizard.py"))
	cmd.Dir = dir
	cmd.SysProcAttr = &syscall.SysProcAttr{HideWindow: true, CreationFlags: 0x08000000}
	return cmd.Run()
}

func main() {
	if err := install(); err != nil {
		text, _ := syscall.UTF16PtrFromString("Не удалось запустить настройку FlowCI. Скачайте установщик заново.\n" + err.Error())
		title, _ := syscall.UTF16PtrFromString("FlowCI")
		syscall.NewLazyDLL("user32.dll").NewProc("MessageBoxW").Call(0, uintptr(unsafe.Pointer(text)), uintptr(unsafe.Pointer(title)), 16)
	}
}
