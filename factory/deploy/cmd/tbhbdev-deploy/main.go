// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Command tbhbdev-deploy reconciles a signed environment lock with Docker Compose.
package main

import (
	"context"
	"crypto/ed25519"
	"encoding/json"
	"log"
	"net/http"
	"os"
	"os/exec"
	"time"
)

func main() {
	if len(os.Args) != 3 || os.Args[1] != "agent" {
		log.Fatal("usage: tbhbdev-deploy agent CONFIG.json")
	}
	data, err := os.ReadFile(os.Args[2])
	if err != nil {
		log.Fatal(err)
	}
	a := agent{docker: docker}
	if err := json.Unmarshal(data, &a.config); err != nil {
		log.Fatal(err)
	}
	if len(a.Key) != ed25519.PublicKeySize || a.Environment == "" || a.Listen == "" || a.LockURL == "" {
		log.Fatal("configure a public key, environment, listen address and lock URL")
	}
	a.rejectedDir = os.Args[2] + ".rejected"
	if err := os.MkdirAll(a.rejectedDir, 0700); err != nil {
		log.Fatal(err)
	}
	mux := http.NewServeMux()
	mux.HandleFunc("GET /status", a.serveStatus)
	server := http.Server{Addr: a.Listen, Handler: mux, ReadHeaderTimeout: 5 * time.Second, WriteTimeout: 5 * time.Second}
	go func() {
		for {
			if err := a.reconcile(); err != nil {
				log.Print(err)
			}
			time.Sleep(30 * time.Second)
		}
	}()
	log.Fatal(server.ListenAndServe())
}

func docker(image string, args ...string) ([]byte, error) {
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Minute)
	defer cancel()
	cmd := exec.CommandContext(ctx, "docker", args...)
	cmd.Env = append(os.Environ(), "IMAGE="+image)
	return cmd.Output()
}
