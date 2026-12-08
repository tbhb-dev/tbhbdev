// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Code generated for the interface check fixture. DO NOT EDIT.

package consumer

import "io"

type GeneratedFake struct{}

func (GeneratedFake) Generate() {}

type ReaderFake struct{}

func (ReaderFake) Read([]byte) (int, error) { return 0, io.EOF }

var _ io.Reader = ReaderFake{}
