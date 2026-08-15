package main

import (
	"fmt"
	"os"
	"os/exec"
	"os/signal"
	"time"
)

const (
	wslDist        = "Ubuntu"
	wslProjectPath = "/home/dio/MangaCN"
	venvDir        = "/home/dio/.venv"
	defaultPort    = "8000"
)

func main() {
	// Parse -port argument
	port := defaultPort
	if len(os.Args) >= 3 && os.Args[1] == "-port" {
		port = os.Args[2]
	}

	// ── Header ──
	fmt.Println("═══════════════════════════════════════════")
	fmt.Println("  MangaCN Web Launcher")
	fmt.Println("═══════════════════════════════════════════")
	fmt.Printf("  WSL dist:  %s\n", wslDist)
	fmt.Printf("  Project:   %s\n", wslProjectPath)
	fmt.Printf("  Port:      %s\n", port)
	fmt.Println("═══════════════════════════════════════════")
	fmt.Println("  Close this window → stop the service")
	fmt.Println()

	// ── Build WSL command ──
	cmdStr := fmt.Sprintf(
		"cd %s && source %s/bin/activate && manga-translator web --host 0.0.0.0 --port %s",
		wslProjectPath, venvDir, port,
	)
	cmd := exec.Command("wsl.exe", "-d", wslDist, "--", "bash", "-c", cmdStr)
	cmd.Stdout = os.Stdout
	cmd.Stderr = os.Stderr

	// ── Start WSL ──
	if err := cmd.Start(); err != nil {
		fmt.Fprintf(os.Stderr, "\n✗ Failed to start WSL: %v\n", err)
		fmt.Print("\nPress Enter to exit...")
		fmt.Scanln()
		os.Exit(1)
	}

	// ── Ctrl+C handler ──
	// 关闭窗口时只停止 manga-translator，不关闭整个 WSL 会话，
	// 避免 WSL 内的 Ollama 服务被连带终止。
	sig := make(chan os.Signal, 1)
	signal.Notify(sig, os.Interrupt)

	// ── Wait for WSL to finish ──
	done := make(chan struct{}, 1)
	go func() {
		cmd.Wait()
		close(done)
	}()

	select {
	case <-done:
		// 正常退出
	case <-sig:
		fmt.Println("\n\nShutting down...")
		// V2.1.7.2：先发 SIGTERM（pkill），等待 5 秒后发 SIGKILL（pkill -9）兜底
		// 仅停止 manga-translator，WSL 实例保持运行（Ollama 不受影响）
		// V2.1.7.2 修复：pkill 用正则 manga[-_]translator 同时匹配两种启动方式
		//   - manga-translator web（pip 入口，连字符）
		//   - python -m manga_translator web（模块入口，下划线）
		// 之前只匹配连字符导致用户用 python -m 启动时进程无法被杀掉
		killCmd := exec.Command("wsl.exe", "-d", wslDist, "--", "bash", "-c", "pkill -f 'manga[-_]translator web'")
		killCmd.Run()
		// 等待进程自然退出，超时 5 秒后发 SIGKILL 强制终止
		select {
		case <-done:
			// SIGTERM 成功退出
		case <-time.After(5 * time.Second):
			fmt.Println("\nForcing kill (SIGKILL)...")
			// V2.1.7.2：pkill -9 强制终止 WSL 内的 manga-translator 进程
			kill9Cmd := exec.Command("wsl.exe", "-d", wslDist, "--", "bash", "-c", "pkill -9 -f 'manga[-_]translator web'")
			kill9Cmd.Run()
			// 再等待 3 秒，然后 kill wsl.exe 本身
			select {
			case <-done:
				// SIGKILL 后退出
			case <-time.After(3 * time.Second):
				cmd.Process.Kill()
				<-done
			}
		}
	}

	fmt.Println("\nService stopped. Press Enter to exit...")
	fmt.Scanln()
}