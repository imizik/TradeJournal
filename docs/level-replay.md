# Blind level replay

Open **Market Lens → Blind replay** on the private owner site. The browser receives the previous session in 30-minute candles and the opening 15 minutes of stock and SPY prices. Pick a price, a bullish or bearish bias, or pass. Flag familiar history before reveal. A previously visited level can break again. Locking is final and shared between devices. Refresh after a lost response before trying again.

## Data and privacy

The operator supplies the fixed private file `backend/data/level_replay_v1.json` in persistent runtime storage, outside the repository and web root. The API checks its exact digest before use. An absent or mismatched file blocks the exercise. Never replace the deck under an existing study. Preserve the deck and `backend/data/level_replay.sqlite3` together with private runtime backups. The separate offline exercise uses the same charts and does not sync. Do not count the same decision twice.

Only an explicit POST records a choice. The single-host SQLite transaction accepts the next index once, accepts an identical retry without writing and rejects conflicts. The server supplies UTC timestamps. Only locked results include dates, symbols and later bars. The owner's results endpoint omits all candles, all free-text notes and all unrevealed mornings. It can be read on request from the existing private environment. No connector grants, scheduled checks, notifications, broker actions or journal writes.

## What the score measures

One random stock on each of 100 different shuffled historical dates. A minute must close strictly beyond the level after 09:45 ET and by 10:15. The next entry is one full minute after that close and the exit 15 minutes after entry. Auto takes the closer opening extreme, high on ties, and follows the crossing direction. Both simulate $1,000 of stock at fractional size with short availability and 3¢ per share each way. The stress doubles friction. No option pricing, borrow fees, taxes or verified fills.

Passes and nontriggers earn zero. Auto still runs on passes. Recognized or unpriceable pairs are excluded. The change from Auto applies passes first, level choice second, then the chosen side. This attribution depends on order. The formal screen runs after 100 locks. It requires 90 scored mornings, 30 distinct weeks and 30 triggered personal trades. Both net and paired advantage must have positive lower limits in a 95% interval from 10,000 resamples of Monday weeks. Advantage must stay positive in both play-order halves and after removing its best day. Both means must stay positive at 6¢. Drawdown uses historical date order. Reused history, familiar charts and learning during play limit inference. Even a strong result needs independent forward testing.
