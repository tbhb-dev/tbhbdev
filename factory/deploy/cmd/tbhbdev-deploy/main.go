// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Command tbhbdev-deploy reconciles a signed environment lock with Docker Compose, promotes releases into signed locks and signs break-glass locks.
package main

import (
	"context"
	"crypto/ed25519"
	"encoding/json"
	"log"
	"net/http"
	"os"
	"os/exec"
	"path/filepath"
	"time"
)

func main() {
	if len(os.Args) == 7 && os.Args[1] == "break-glass" {
		runBreakGlass(os.Args[2:])
		return
	}
	if len(os.Args) != 3 || (os.Args[1] != "agent" && os.Args[1] != "promote") {
		log.Fatal("usage: tbhbdev-deploy agent|promote CONFIG.json, or break-glass CONFIG.json ENVIRONMENT COMPONENT IMAGE REASON")
	}
	data, err := os.ReadFile(os.Args[2])
	if err != nil {
		log.Fatal(err)
	}
	if os.Args[1] == "promote" {
		runPromote(data)
		return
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
	server := http.Server{Addr: a.Listen, Handler: a.handler(), ReadHeaderTimeout: 5 * time.Second, WriteTimeout: 5 * time.Second}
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

// runPromote serves the signed locks in the configured directory, checks them every 30 seconds and requests the releases list every two minutes.
func runPromote(data []byte) {
	var c promoteConfig
	if err := json.Unmarshal(data, &c); err != nil {
		log.Fatal(err)
	}
	if c.Dir == "" || c.Listen == "" || c.ReleasesURL == "" || c.AppliedURL == "" || len(c.Components) == 0 {
		log.Fatal("configure a key file, directory, listen address, releases URL, applied URL and components")
	}
	p, err := newPromoter(c)
	if err != nil {
		log.Fatal(err)
	}
	if err := os.MkdirAll(c.Dir, 0700); err != nil {
		log.Fatal(err)
	}
	go func() {
		for {
			if err := p.promote(); err != nil {
				log.Print(err)
			}
			time.Sleep(30 * time.Second)
		}
	}()
	server := http.Server{Addr: c.Listen, Handler: http.FileServer(http.Dir(c.Dir)), ReadHeaderTimeout: 5 * time.Second, WriteTimeout: 5 * time.Second}
	log.Fatal(server.ListenAndServe())
}

// runBreakGlass deploys one image by hand: args are the promote configuration, environment, component, image and reason.
func runBreakGlass(args []string) {
	data, err := os.ReadFile(args[0])
	if err != nil {
		log.Fatal(err)
	}
	var c promoteConfig
	if err := json.Unmarshal(data, &c); err != nil {
		log.Fatal(err)
	}
	p, err := newPromoter(c)
	if err != nil {
		log.Fatal(err)
		return
	}
	operator := os.Getenv("SUDO_USER")
	if operator == "" {
		operator = os.Getenv("USER")
	}
	if err := p.breakGlass(args[1], args[2], args[3], args[4], operator); err != nil {
		log.Fatal(err)
	}
	log.Printf("signed %s lock for %s; delete %s to resume promotion", args[1], args[2], filepath.Join(c.Dir, "hold-"+args[1]))
}

func docker(image string, args ...string) ([]byte, error) {
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Minute)
	defer cancel()
	cmd := exec.CommandContext(ctx, "docker", args...)
	cmd.Env = append(os.Environ(), "IMAGE="+image)
	return cmd.Output()
}
