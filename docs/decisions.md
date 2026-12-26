# Decisions

## 1. The model picks from a list instead of writing SQL

**Rejected:** letting the model write SQL against the raw tables.

Generated SQL can be valid and still wrong, for example by joining readings to shipments and counting each shipment 12 times. Nobody notices, because the number looks normal. With a semantic layer, the worst mistake is choosing the wrong metric, and the answer shows which one was used.

**Cost:** questions outside the model are refused until someone adds the metric.

## 2. Answers are worded in code

**Rejected:** giving the rows to the model for a friendly summary.

A summary step adds cost and one more place for a number to change. A template can't misquote. For questions about documents, where wording matters, a model may answer, but only as short JSON that cites the passages it was given.

**Cost:** the text is plain.

## 3. Policy runs after planning, not in the prompt

**Rejected:** telling the model which columns each role may see.

A prompt is a request. Code is a control. One test replaces the planner with a hostile one and checks that access rules still hold.

## 4. Separate roles for asking and approving

The deployed runtime can pause a run but can't approve it. If it could, anyone who can ask could also approve.

**Cost:** a real deployment needs a small approval service, which this repo does not include.

The local demo page is the exception: there, one person plays both parts. It has no login, so it answers only on the computer it runs on. Never put it on a network.

## 5. NetworkX instead of a graph database

The graph is small and rebuilt from the warehouse at start-up. A graph database would add a service to run without changing the answers. The point to revisit this is when the graph no longer fits in memory, or when several services need to write to it.

## 6. "Not assessed" is a rating

When the control review has no evidence, or a check crashes, it says so. Counting that as a fail punishes honest gaps. Counting it as a pass hides them. So the score covers only what was assessed, and coverage is always shown next to it.

**Cost:** two numbers to explain instead of one.

## 7. Dispatch rules are code

The call assistant may use a model to pull facts from speech. The choice between an engineer, a replacement trailer and an emergency call is a short list of rules that an operations manager can read and correct.

## 8. Save tokens before changing model

Changing model means testing everything again. Fixing prompt order, sending fewer chunks and shortening the output do not. Fine-tuning comes last, because it adds a fixed monthly cost and may force a model change.

## 9. The model's confidence is not evidence

**Rejected:** sending a field to a person when the model reports low confidence.

A model can be sure and wrong. The document intake asks questions that code can answer, such as whether the shipment exists and whether its carrier matches.

**Cost:** a wrong value that nothing can contradict gets through. The pallet count in the samples shows this. The fix is another source to compare with, not a better prompt.

## 10. A team of agents only where the data is split

**Rejected:** one agent with every tool, and agents that chat with each other.

The incident team exists because the temperature curve alone can't separate a dead cooling unit from a drifting sensor. The specialists pass typed findings, not messages, so a hostile driver's note can't travel from one agent to the next. The rest of this repo uses one agent, because one is enough.

**Cost:** more steps, and a scoring rule that an expert has to maintain.

## 11. The assistant brings the question, not the permissions

The MCP server could have exposed the database. Instead it exposes the governed metrics, with the role fixed at start-up and no tool that approves.

**Cost:** an assistant can't explore the raw tables.
