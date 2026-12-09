// The `[analytics]` table of the user config. The Go loader and this schema
// validate the same examples from testdata/analytics-settings.
package settings

// A text setting is a string with a non-space character.
#Text: string & =~"\\S"

#Analytics: {
	host?:                  #Text
	port?:                  int & >=1 & <=65535
	database?:              #Text
	user?:                  #Text
	password_file?:         #Text
	reader_password_file?:  #Text
	grafana_password_file?: #Text
	loader_password_file?:  #Text
	owner_role?:            #Text
	loader_role?:           #Text
	reader_role?:           #Text
	grafana_role?:          #Text
	loader_enabled?:        bool

	// The four roles differ once their defaults apply.
	let roles = [
		{k: "owner", v: *owner_role | "analytics_owner"},
		{k: "loader", v: *loader_role | "analytics_loader"},
		{k: "reader", v: *reader_role | "analytics_reader"},
		{k: "grafana", v: *grafana_role | "grafana_reader"},
	]
	_distinct: true & len({for r in roles {(r.v): _}}) == 4
}
