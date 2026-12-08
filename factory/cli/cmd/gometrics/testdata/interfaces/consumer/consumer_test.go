// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package consumer_test

import "test/interfaces/consumer"

type fake struct{}

func (*fake) Send(consumer.Request) {}
func (*fake) Store(string)          {}

var _ consumer.Good = (*fake)(nil)
