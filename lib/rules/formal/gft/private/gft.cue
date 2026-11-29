// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Schemas of the goal-function tree data. Each definition is closed, so a
// field that is not named here is an error.
package gft

#Id: =~"^[A-Za-z][A-Za-z0-9_.-]*$"

// A goal is one value or a list of values of a state variable.
#Goal: string | [...string]

#Trigger: {
	id:   #Id
	leaf: #Id
}

// A function of the tree. Its output state vector says which values of which
// state variables count as success; its children are the functions it needs.
#Node: {
	id:        #Id
	function:  string & !=""
	output:    {[string]: #Goal}
	children?: [...#Id]
	gate?:     "AND" | "OR"
	role?:     "sense" | "decide" | "respond"
	detection?:         bool
	implicit_dont_act?: bool
	triggers?: [...#Trigger]
}

// One file of the tree: a phase or a shared fragment.
#Fragment: {
	fragment: string & !=""
	nodes: [...#Node]
}

#Registry: {
	variables: [...{
		id:          #Id
		description: string & !=""
	}]
}

// An event of the fault tree. An event with no children is a leaf, and only
// an event with children has a gate.
#Event: {
	id:          #Id
	description: string & !=""
	children?: [_, ...] & [...#Id]
	if children != _|_ {
		gate: "AND" | "OR"
	}
	variables?: [...#Id]
}

#FaultTree: {
	top_events: [#Id, ...]
	events: [...#Event]
}
