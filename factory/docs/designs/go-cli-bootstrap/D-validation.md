---
type: Design Appendix
title: Validation costs
description: Compare five ways to check typed settings after `koanf` has loaded them.
tags: [cli, go, design]
status: draft
parent: README.md
---

<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright Tony Burns -->

# Validation costs

[Design overview](README.md)

<!-- cspell:words cfgbench gengotypes inittrace invopop koanf mapstructure ozzo santhosh stdlib tekuri -->

`Koanf` merges inputs. After merging, discarded keys and their source files are unavailable. For all five options, `load` checks the original keys, decodes with `mapstructure` `ErrorUnused: true` and records origins. Unknown keys fail even in an overridden file. For a known key, report its path and effective source alongside a fix from the schema. A cross-field diagnostic includes both paths and sources. The operator needs a separate command to check a correction. [Loader contract](D-configuration.md) · [Decoder options](https://pkg.go.dev/github.com/go-viper/mapstructure/v2#DecoderConfig)

| Option | Checks and diagnostic work |
| --- | --- |
| go-playground/validator | Reflects on typed fields. Tags cover bounds, formats, and field comparisons. Register a struct check for role relationships. Map the field namespace, tag and parameter to the config key and hint. Unknown fields have already disappeared after struct decoding. [validator](https://pkg.go.dev/github.com/go-playground/validator/v10) |
| invopop/jsonschema + santhosh-tekuri/jsonschema | Reflect the struct to JSON Schema, then check a JSON-compatible map. A closed object rejects extras before struct decoding. Keep the schema closed at nested objects too. Convert the instance location and failing keyword to a key and hint. Preserve numeric precision and give file positions from the loader. Cross-key comparisons may need Go. Generating the schema at build time can remove reflection from the executable. [Reflector](https://pkg.go.dev/github.com/invopop/jsonschema) · [Validator](https://pkg.go.dev/github.com/santhosh-tekuri/jsonschema/v6#ValidationError) |
| Embedded CUE | Compile a closed `#Config`, unify the decoded map, check concrete values. Handles unknown fields, bounds, and relationships in one language. Select the data path from a CUE error. A constraint position may point into the schema, so use the loader's origin for the input. Keep CUE's evaluation and dependencies off the help path if used. [Go API](https://pkg.go.dev/cuelang.org/go/cue) |
| ozzo-validation | Explicit field rules and Go functions handle ranges, conditional and cross-field checks. Nested error maps supply field keys. Map rule codes to fixes. Only the strict decoder sees surplus input keys. The core rules used here link one external module. [`ozzo`](https://pkg.go.dev/github.com/go-ozzo/ozzo-validation/v4) |
| Typed Go methods + CUE parity | Pure methods return the key segments, rule, and correction directly. The registry and strict decoder catch unknown keys. A cached test runs the same valid and invalid maps through both paths, including missing, zero, wrong type, extra key, bounds and cross-field cases. Keep a fixture per constraint and fail on disagreement. `cue exp gengotypes` can produce the types but can't express every CUE constraint as a Go type. [CUE generation](https://cuelang.org/docs/reference/command/cue-help-exp-gengotypes/) |

## Native measurements

Go 1.27.3, darwin/arm64, `cgo` off. Each separate binary parsed one integer argument and actually checked the same inclusive 1 to 65535 range. Each accepted 5432 and rejected 65536. The CUE binary embedded the definition. The JSON Schema binary linked both libraries and compiled its reflected schema in main. The methods binary represents production code with the CUE checker confined to tests. `Koanf`, file loading, and Cobra are common costs omitted from all five.

| Probe (pinned version) | External modules linked | Binary bytes | Init ms | Init bytes | Init allocations | Spawn through validation, median ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| method (stdlib) | 0 | 1,365,826 | 0.090 | 9,240 | 30 | 3.635 |
| `ozzo` v4.3.0 | 1 | 3,698,978 | 0.320 | 15,856 | 107 | 3.961 |
| validator v10.28.0 | 8 | 5,309,490 | 0.893 | 375,760 | 1,282 | 4.356 |
| `invopop` v0.13.0 + santhosh-tekuri v6.0.2 | 8 | 3,928,578 | 2.760 | 1,818,136 | 22,823 | 6.023 |
| CUE v0.14.2 | 10 | 13,238,530 | 2.506 | 821,408 | 4,235 | 7.264 |

Run from the scratch module `cfgbench`. Each `cmd/<probe>` contains a main with the same typed port. The checks call `Validate`, `ValidateStruct`, `New().Struct`, `Reflect/AddResource/Compile/Validate` or `CompileString/Unify/Validate` respectively. Keep the recorded probe flags below. Issue 21 measures the released command-line tool with its own release flags. The raw trace is one fresh process per probe. Sum the clock column, never the timestamp after `@`. Trace totals stop before main. Measure end-to-end time with warm files and tracing off.

```sh
export GOWORK=off GOTOOLCHAIN=local CGO_ENABLED=0
go build -trimpath -ldflags='-s -w' -o bin/ ./cmd/...
for p in method ozzo validator jsonschema cue; do
  GODEBUG=inittrace=1 "bin/$p" 5432 2>"$p.trace" || exit 1
  if "bin/$p" 65536; then exit 1; fi
  awk '/^init / && / ms clock,/ {t+=$5; b+=$8; a+=$10}
       END {print t,b,a}' "$p.trace"
  wc -c < "bin/$p"
  go list -deps -f '{{with .Module}}{{.Path}}{{end}}' "./cmd/$p" |
    sort -u | rg -v '^$|^cfgbench$' | wc -l
done
```

```python
from pathlib import Path
from statistics import median
from subprocess import run
from time import perf_counter_ns

probes = sorted(Path("bin").iterdir())
samples = {p: [] for p in probes}
for p in probes:
    run([p, "5432"], check=True)
for i in range(21):
    k = i % len(probes)
    for p in probes[k:] + probes[:k]:
        start = perf_counter_ns()
        run([p, "5432"], check=True)
        samples[p].append((perf_counter_ns() - start) / 1e6)
for p in probes:
    print(p.name, median(samples[p]))
```

**Decision.** Use typed methods and keep CUE in the parity test. This gives the smallest binary, the least init work and direct control over key-specific fixes. The cost is maintaining the checks in two places. Require a failing parity case in the same PR as every constraint change. These measurements compare one small schema on one platform. Set the command-line tool's own budgets from the linked release binary. [Performance checks](F-telemetry-and-startup.md)
