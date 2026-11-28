# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Public API of tbhb_rules_tla."""

load("//private:tla_model_check.bzl", _tla_model_check_test = "tla_model_check_test")

tla_model_check_test = _tla_model_check_test
