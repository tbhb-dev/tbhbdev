// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package main

import (
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"time"
)

// breakGlass signs a lock that holds one component at the given image and
// freezes the environment's promotion so promote doesn't replace it. It reads
// no release list, so a broken release workflow doesn't stop it. It appends
// who, when, what and why to break-glass.jsonl in the lock directory.
func (p *promoter) breakGlass(environment, component, image, reason, operator string) error {
	switch {
	case environment != "dqt" && environment != "prd":
		return fmt.Errorf("environment %q is not dqt or prd", environment)
	case p.Components[component] == "":
		return fmt.Errorf("component %q is not in the promote configuration", component)
	case !pinnedImage.MatchString(image):
		return fmt.Errorf("image %q is not pinned by digest", image)
	case reason == "":
		return errors.New("give a reason for the break-glass deploy")
	}
	record, err := json.Marshal(map[string]string{"at": p.now().UTC().Format(time.RFC3339), "operator": operator,
		"environment": environment, "component": component, "image": image, "reason": reason})
	if err != nil {
		return err
	}
	record = append(record, '\n')
	// Hold first so a promote pass can't replace the lock between the two writes.
	if err := os.WriteFile(filepath.Join(p.Dir, "hold-"+environment), record, 0600); err != nil {
		return err
	}
	if err := p.writeLock(environment, map[string]string{component: image}); err != nil {
		return err
	}
	log, err := os.OpenFile(filepath.Join(p.Dir, "break-glass.jsonl"), os.O_APPEND|os.O_CREATE|os.O_WRONLY, 0600)
	if err != nil {
		return err
	}
	_, err = log.Write(record)
	return errors.Join(err, log.Close())
}
