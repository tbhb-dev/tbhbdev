// Shape of loop_conform/criteria.json. Vet with -d '#Catalog'.
package loopcriteria

#Criterion: {
	id:     string & !=""
	level:  "MUST" | "SHOULD"
	checks: [...string & !=""]
}

#Check: {
	id:       string & !=""
	criteria: [string & !="", ...]
	input:    string & !=""
}

#Catalog: {
	criteria: [...#Criterion]
	checks: [...#Check]
}
