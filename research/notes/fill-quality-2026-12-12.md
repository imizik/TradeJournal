# Fill quality: what makes the owner's option fills bad, and would a simple order rule fix it?

**Run once on 2026-12-12. No order rule passed. Most of the measured cost is in 0DTE contracts, buys in the first five minutes and exits of cheap contracts after a 20%+ drop, but none of six pre-registered rules kept money on the holdout once the trades they would have missed were counted. Closed; do not rerun without historical option quotes or the broker's order history.**

Run by GPT-6.3 Astra from a pre-registered protocol (written before the first result; hash checked). The protocol, code and dollar results are private and were reported to the owner; this note keeps to counts and percentages.

## What was measured

Every option fill from 2025-07-10 to 2026-11-20 (4,247 eligible after dropping `csvfix` fills with made-up times; 4,188 priced, 1.4% unpriced) against the one-minute VWAP of that contract (Alpaca option bars). Positive slippage = worse for the owner. Discovery before 2026-06-01, holdout 2026-06-01 to 2026-11-20 (236 trades, 93 days). Day-block bootstrap, 10,000 resamples.

## Results

- **Headline:** 38.9 bp worse than the fill minute's VWAP, which reproduces the 2026-12-10 finding (about 36 bp). Contracts under $1: 95 bp. Dropping fills larger than 25% of the minute's volume (his own print dominates the VWAP) raises it to 59 bp, so the plain number understates the gap.
- **Where it concentrates:** 0DTE fills were 27% of fills and about half the cost (buys 124 bp). Buys from 9:30 to 9:35 averaged 258 bp. Exits at least 20% under cost were 16% of sells and about 46% of sell-side cost (126 bp); exits of $0.50-1 contracts 140 bp.
- **Spread:** no historical quotes exist. The Abdi-Ranaldo estimate from trade bars gave a 0.45% median spread against about 6% seen on live quotes, so the unavoidable half-spread could not be separated from the avoidable part.
- **Rules (holdout, strict trade-through fills):** buy limit then cancel, skip contracts under $1, cap size at 50% of the prior minute's volume, and an exit limit then chase all lost. Skipping sub-$1 contracts gave up more winning trades than it saved. Buy limit at the last close then chase after a minute, and waiting until 9:35, were positive point estimates whose intervals crossed zero and that went to about zero or negative with the top five trades removed.
- **Caveat on the two near-misses:** chased or delayed orders were filled at the minute's VWAP plus the owner's median slippage, which was exactly zero in every bucket (many minutes hold only his own print). His mean slippage is +39 bp, so both rules are flattered.

## What it means

No ticket guardrail or order rule is supported. The descriptive pattern is worth knowing as a habit (0DTE, the first five minutes, and panic exits of cheap contracts are where fills are worst), not as a rule. At the recent trading pace the whole measured gap is a few thousand dollars a year, and its avoidable share is unknown.
