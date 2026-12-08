// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Shared CUE schemas for standard and arc42 documentation pages.
package docs

#StandardFrontmatter: {
	type:        "Standard"
	id:          string & =~"^[a-z0-9]+(-[a-z0-9]+)*$"
	practice:    string & =~"\\S"
	title:       string & =~"\\S"
	description: string & =~"\\S"
	status:      "draft" | "active" | "deprecated"
	owner:       string & =~"\\S"
	updated:     string & =~"^[0-9]{4}-[0-9]{2}-[0-9]{2}$"
	tags?:       [...(string & =~"^[a-z0-9]+(-[a-z0-9]+)*$")]
	generated?:  [...{...}]
	verified?:   {...}
}

#StandardRule: {
	id:          string & =~"^[a-z0-9]+(-[a-z0-9]+)*-[0-9]{3}$"
	level:       "must" | "should"
	rule:        string & =~"\\S"
	reason:      string & =~"\\S"
	enforced_by: string & =~"\\S"
}

#StandardPage: {
	frontmatter: #StandardFrontmatter
	title:       string & =~"\\S"
	headings:    ["Purpose", "Scope", "Rules", "How it's checked", "Exceptions", "Related"]
	rules:       [#StandardRule, ...#StandardRule]
}

#Arc42Page: {
	title:        string & =~"\\S"
	section?:     int & >=1 & <=12
	body:         string & =~"\\S"
	frontmatter?: {...}
}
