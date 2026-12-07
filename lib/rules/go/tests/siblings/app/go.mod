// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

module example.com/siblings/app

go 1.27

require example.com/siblings/lib v0.0.0

replace example.com/siblings/lib => ../lib
