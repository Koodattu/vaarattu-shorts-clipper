# Finding missed Finnish Shorts

## What changed in conversation-v15

Keep the original transcript and chat scans. The transcript scan owns six minutes at a time
with up to 90 seconds of surrounding speech on both sides, expanded to complete passages.
Dense sections split at passage boundaries if the request exceeds the provider budget.
The first prompt, full word IDs, scores, and normal verification remain unchanged.

OpenAI Luna Low now checks up to eight empty sections again when fewer than 20 distinct
candidates reached verification. Sample across the eligible sections in time order.
Skip unreadable sections, cores shorter than 90 seconds and those already represented by a
shortlisted idea. Stop once all slots are filled. No extra scan on saved-proposal recovery.
The added calls share the recording's spending limit. They can add latency and use remaining
budget. The review queue still holds at most ten picks.

The second prompt marks BEFORE, CORE and AFTER, preserving pauses, source seconds and
one ID per passage. It asks for two connected beats, including dry questions, reversals
and quiet explanations. Only a payoff anchored in CORE qualifies. The setup or continuation
may cross a boundary. Resolve the last line to its actual final word locally. Keep at most
one complete, source-valid candidate per section, with substance and payoff both at least 3.
Check for duplication and English dialogue without creator evidence before verification.
Only these new leads get the extra verification guidance about rhetorical questions.
The review audit identifies the source as Second look.

## Paired pilot

Four older Finnish VODs, 14 six-minute cores, 84 minutes before overlap. Historical approvals
informed section selection. Both models saw identical Turbo text, times, instructions and schema
at low effort. The models were blind to reviews and each other's suggestions. No audio, pictures,
chat, full VOD requests, ranking or rendering in the paired scan.

| Sample | Archived run prefix | Zero-based six-minute sections |
| --- | --- | --- |
| Development | 32917ac | 1, 13, 22 |
| Development | 734e706 | 10, 30, 35 |
| Comparison | 4c5df61 | 44, 50, 77, 78 |
| Comparison | 8713914 | 19, 20, 28, 33 |

| First pass | Proposals | Input tokens | Output tokens | Estimated USD | Approved cut matches |
| --- | ---: | ---: | ---: | ---: | ---: |
| GPT-6 Luna | 14 | 79,977 | 5,734 | 0.0109 | 7/9 |
| GPT-6.3 Astra | 23 | 79,977 | 3,630 | 0.9123 | 6/9 |

An approved interval counts once if its midpoint is in the sample and a proposed interval
from the same recording covers at least half of **both** intervals. Check meaning separately.
Two Astra cuts had the right subject but were much shorter than the approved version.
Both models matched all four approved cuts on the comparison streams.

Grouping proposals by overlap of at least half the shorter interval gave 12 shared groups
and 10 additional Astra groups. This loose grouping can merge adjacent jokes. One extra
Astra group matched a missed approval about physical games. Others include the healer quip
and disappearing loot. An extra suggestion is not evidence that the creator would post it.

Several replacement prompts and a three-minute scan were tried on development sections.
Shorter windows found the MMO joke but matched only 2/5 approved cuts versus 3/5 originally.
The supplemental prompt recovered that joke without removing either longer cut. On the four
empty sections the new pass produced two leads. The verifier accepted the MMO joke and
rejected an Xbox aside. The other two remained empty. This brings discovery to 8/9 matches
in this deliberately selected sample. The improvement was on development data. The physical
games clip remains missed. No improvement in overall posting rate has been established.

At [Astra standard pricing](https://developers.openai.com/api/docs/models/gpt-6.3-astra),
scaling the paired scan to 60 similar calls gives about $3.91 for six hours of discovery.
The equivalent Luna estimate is $0.047. Repricing 65 previous Luna scans with at least eight
logged discovery calls per hour at $8 and $40 per million input and output tokens gives a
six-hour median of $3.57, middle half $2.89–$4.07, before any cache adjustments.
All pilot variants and verifier probes together used an estimated $0.95493. Eight compact
Luna rechecks in the experiment cost $0.00388 before verification. Actual usage varies.

## Repeating the measurement

1. Freeze VOD IDs and sections before comparing. Include randomly chosen stretches, sections
   with no previous picks, approved cuts near boundaries and English dialogue controls.
   Hold out whole recordings for evaluation. Keep the primary scan and extra calls separate.
2. Use the same saved Turbo words with discovery windows and Proposals for both models.
   Keep one isolated ledger, a combined dollar cap and no output retries for trials.
   Log failed sections separately. Save source IDs and resolve them before scoring.
3. Use the interval rule above for approved cuts. For new leads, read the pooled excerpts
   without model names, check the VOD and mark keep, skip or unsure. Mark cut quality separately.
   Inspect a random sample of joint misses manually to catch blind spots shared by both models.
4. Report discovery, deduplication, verification, top-ten placement and actual approvals
   separately. Compare additional keeps per hour and cost per additional keep. Avoid treating
   unreviewed moments as negatives. Repeat with fresh streams before changing the main model.

Local pilot files in `.cache/discovery-pilot/` include `sample.json` with frozen intervals and
group membership, `review.md` with 24 blinded excerpts and source links, `key.md` with model
attribution and `replay/` with offline checks of the four empty cores. These contain source
material and stay outside Git.
