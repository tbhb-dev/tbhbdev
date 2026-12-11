// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package githubcontent

import (
	"errors"

	"go.tbhb.dev/tbhbdev/factory/content/ref"
	"go.tbhb.dev/tbhbdev/factory/content/write"

	"go.tbhb.dev/tbhbdev/factory/cli/internal/contentports"
)

// ErrNotIssue is the cause of a refusal to send a payload that is not for an issue.
var ErrNotIssue = errors.New("githubcontent: the sealed payload is not for an issue")

// ErrNoTitle is the cause of a refusal to send an issue payload whose patch set no title: the
// adapter sends the title and body together and would blank the live title.
var ErrNoTitle = errors.New("githubcontent: the sealed payload sets no title")

// Payload turns a sealed issue write into the payload the adapter sends.
func Payload(sealed write.Sealed) (contentports.Payload, error) {
	target := sealed.Ref()
	if target.Kind != ref.Issue {
		return contentports.Payload{}, &contentports.Error{Code: contentports.CodeInvalid, Cause: ErrNotIssue}
	}

	title, ok := sealed.Title()
	if !ok {
		return contentports.Payload{}, &contentports.Error{Code: contentports.CodeInvalid, Cause: ErrNoTitle}
	}

	return contentports.Payload{
		Title: title,
		Body:  string(sealed.Body()),
		Ref:   contentports.Ref{Owner: target.Repo.Owner, Repo: target.Repo.Name, Number: target.Number},
		Seen:  sealed.Seen(),
	}, nil
}
