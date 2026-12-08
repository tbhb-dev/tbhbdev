// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Shared CUE schemas for standard and arc42 documentation pages.
package docs

#KebabID: string & =~"^[a-z0-9]+(-[a-z0-9]+)*$"
#NonEmpty: string & =~"\\S"
#DateYMD: string & =~"^[0-9]{4}-[0-9]{2}-[0-9]{2}$"

#StandardFrontmatter: {
	type:        "Standard"
	id:          #KebabID
	practice:    #NonEmpty
	title:       #NonEmpty
	description: #NonEmpty
	status:      "draft" | "active" | "deprecated"
	owner:       #NonEmpty
	updated:     #DateYMD
	tags?:       [...#KebabID]
	generated?:  [...{...}]
	verified?:   {...}
}

#StandardRule: {
	id:          string & =~"^[a-z0-9]+(-[a-z0-9]+)*-[0-9]{3}$"
	level:       "must" | "should"
	rule:        #NonEmpty
	reason:      #NonEmpty
	enforced_by: #NonEmpty
}

#StandardPage: {
	frontmatter: #StandardFrontmatter
	title:       #NonEmpty
	headings:    ["Purpose", "Scope", "Rules", "How it's checked", "Exceptions", "Related"]
	rules:       [#StandardRule, ...#StandardRule]
}

#Arc42Page: {
	title:        #NonEmpty
	section?:     int & >=1 & <=12
	body:         #NonEmpty
	frontmatter?: {...}
}
