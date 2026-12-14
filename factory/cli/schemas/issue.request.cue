package content

// Request issue written by the CLI's title and question flags.
#Variant: #Draft & {
	object:  "issue"
	variant: "request"
	metadata: {
		type!: "Request"
		fields!: {
			handler?: #Handler
			...
		}
		...
	}

	blockOrder: ["title", "question"]
	blocks: close({
		title: #DraftBlock & {
			kind:    "heading"
			level:   1
			heading: string & !=""
		}
		question: #DraftBlock & {
			kind:    "section"
			heading: "Question"
			metrics: visible: words: >=1
		}
	})
}
