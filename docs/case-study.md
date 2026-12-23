# Case study: Larkspur Cold Chain

*A fictional engagement. The company, people and targets are invented. It shows how I would run the work.*

## The problem

Larkspur loses vaccine and seafood loads to warm trailers. The operations director wants to know which carriers and trailers cause it. Today each question takes an analyst two days, and three teams count "spoiled" in three ways.

## Discovery: week 1

| I would ask | Why it matters |
| --- | --- |
| Show me the last five questions you waited for. | Real questions set the scope and become the first test cases. |
| Who decides what "spoiled" means? | No tool fixes a definition that nobody owns. |
| What must never appear in an answer? | Driver names, here. This sets the approval step. |
| What happens if an answer is wrong? | It separates "annoying" from "a bad vaccine load gets delivered". |
| Who runs this when I leave? | It decides how much technology is reasonable. |

**What it would change:** the first request was "a chatbot on our data". Discovery turns that into two problems: no shared definitions, and sensors that nobody checks. A chatbot alone would give wrong answers faster.

## Scope

**In:** four metrics, five dimensions, sensor tracing, handling documents, two roles plus an approver.
**Out:** forecasting, write access to any system, customer-facing use.

## Plan

| Weeks | Outcome | Go or no-go |
| --- | --- | --- |
| 1 | Definitions agreed, 30 test questions written with the customer | The director signs off the definitions |
| 2-3 | Agent answers on a copy of the data | 80% of the test questions right, 100% of attacks refused |
| 4 | Metadata review and access rules on the real platform | The security team reviews the threat model |
| 5-6 | Pilot with ten dispatchers | They still use it in the second week |
| 7-8 | Runbook, training, handover | The customer's team ships a new metric without me |

## How success would be measured

- Time from question to answer: from two days to under a minute
- Share of questions refused for lack of a metric, reviewed weekly. That list is the roadmap.
- Cost per answered question, from the usage that the model API reports
- Wrong answers reported by users, each one added to the test set

## Handover

The customer keeps the semantic model, the test set and the [runbook](../delivery-kit/4-handover-runbook.md). Those three matter more than the code.

## What could be reused

The agent, guard, metadata review and cost modules contain nothing about trailers. For the next customer, the work is a new `model.yaml`, a catalog and a set of test questions.
