// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package provider

import "test/interfaces/consumer"

type Adapter struct{}

func (*Adapter) Store(consumer.Request) {}
