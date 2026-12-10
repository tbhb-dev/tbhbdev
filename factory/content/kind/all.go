// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package kind

// NewRegistry returns a registry holding every kind this package defines.
func NewRegistry() (Registry, error) {
	var registry Registry

	for _, entry := range []Kind{
		Commit(), MergeCommit(), DecisionRecord(),
		ReviewEvent(), ReviewVerdict(), ReviewReply(), ReviewDismissal(),
		PR(), Issue(), PRComment(), ReviewComment(), IssueComment(),
	} {
		err := registry.Register(entry)
		if err != nil {
			return Registry{}, err
		}
	}

	return registry, nil
}
