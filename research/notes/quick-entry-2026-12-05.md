# Quick entries: do the entries pay once the exits are taken out?

**Run once on 2026-12-05. No. The entries show no edge, and nothing known at the entry marks the good ones. The under-an-hour profit comes from what was done after the entry.**

Protocol, registered before the extract was taken: [quick-entry](../quick-entry/protocol.json). Code: `backend/scripts/quick_entry_study.py`, run unchanged at `b5786d2`. Dollar results are private and were reported to the owner; this note keeps to counts and percentages.

## What was measured

A clock sells every trade's first lot 60 minutes after entry (or at the close), whatever the owner did, at the option's last traded price less a 3% haircut. Hold time, exits and adds cannot enter that number.

## Results

1,568 trades in the extract, 1,434 scored. 122 had no option print in the 15 minutes before the mark (thin contracts, not missing data), 11 were entered inside the last 5 minutes and 1 does not allocate FIFO.

- **The old split replicates.** Trades closed inside 60 minutes made money (924 trades, 51% won); trades closed later that session (227) and trades held past the session (283) lost.
- **Entries, exits removed.** Mean 60-minute return, clipped at +200%: −5.8% (95% range −8.8% to −2.6%). 34% of entries were up at the hour. The registered entry-edge test fails. Before the haircut the mean is about −3%.
- **The trades closed quickly were not better entries.** Left to the clock they average −3.1% at the hour (range −7.4% to +1.4%), with 36% up, against 51% actually won. The gain on them came from selling inside the hour.
- **The trades that were held were already losing.** Held past 60 minutes: −10.6% at the hour (range −13.3% to −8.0%). The ones closed later that session were already −12% at 15 minutes.
- **The registered selection flag reads false**, because it also required the quick group to be above zero at the hour, and it is not. The reading that fits: the quick profit is made by exits, and the losses are trades already down that were kept.
- **Entry features.** None of the 28 levels (time of day, DTE, side, index or stock, VWAP side, move from the open, moneyness, size, sequence in the day) was a candidate at the registered bar. The ridge model fitted on discovery did not rank the holdout (top third minus bottom third −2.7 points, range −31 to +24).
- **The holdout is thin.** Only 96 trades opened from August 1; trading slowed sharply. The 36 trades from October 20, which no study had read, average −28% at the hour (range −48% to −10%).

Opus tags line up with the clock result (for example `cut_winner_early` 82% up at the hour), which is what tags written with the outcome visible must do. No decision rests on them.

## What it means

- No pre-trade check or size rule follows from the owner's own entries. Three studies have now looked for an entry edge in these trades and found none.
- What separates the outcomes shows after the entry: whether the position is taken off inside the hour or kept while down. That is the cut line's job, already live.
- One run per protocol id: this one is spent.
