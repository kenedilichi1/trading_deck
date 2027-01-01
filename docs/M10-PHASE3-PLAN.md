# M10 Phase 3 — Make the testnet phase produce evidence

**Goal.** Turn the Gate.io testnet and Spot Paper weeks into decisions the owner can trust before going live with $20. The aim is a large sample of well-executed, fully journaled trades, judged the way they would play out at $20, not raw testnet profit.

The background research is summarised in the owner conversation of 2027-01-01. In short: public "AI trading" profits rarely survive honest evaluation; small accounts lose to costs; validating a strategy needs dozens to hundreds of trades; and lead-trader and bot-marketplace results are skewed by survivorship.

All CLAUDE.md rules hold:
- no AI at runtime;
- strategies are the only source of signals;
- the risk manager runs last;
- the desk can only reduce;
- every order has a stop;
- demo/testnet by default;
- owner-only risk config;
- the kill switch wins;
- test before trust;
- journal everything.

## 1. Why the desk barely trades today

| Limit | Where | Effect |
|---|---|---|
| `micro_mode.capital_cap_usdt: 20` | config/crypto_risk.yaml | Testnet trades $20 of the ~1,000 USDT, under micro-mode rules |
| `exposure.max_open_positions: 2` | config/crypto_risk.yaml | Two open trades across every strategy and coin; the biggest throttle |
| One correlated group for BTC/ETH/SOL | config/crypto_risk.yaml | One or two trades use the whole group budget |
| Futures specs list BTC and ETH only; one owner per coin | strategies/crypto, M10 §6 | Strategies block each other |
| Fee gate (8× round-trip fee, ≥1.5R) plus exchange minimums at $20 | micro mode | Many setups are rejected, or forced to oversized risk |
| Strict entry filters | specs | Few signals per week |

## 2. Principle: two books, one truth

- **The testnet book** (≈1,000 USDT) is a *research* book. Its job is sample size and execution proof.
- **The $20 reality view** re-prices every trade as if it had been placed on a $20 account under the micro-mode rules:
  - whether it could be placed at all, given exchange minimums;
  - the real risk % after rounding up to the minimum size;
  - fees as a share of R;
  - whether the fee gate would have rejected it.
- Every result is measured in **R**, never in dollars.
- **Only the $20 curve counts toward promotion to live.** This stops a good 1,000 USDT run from creating false confidence.

## 3. Work items (build order)

Each slice gets its own branch and PR: tests first, then reviewer, plus risk-officer where marked.

### Slice 1: Trade ledger, $20 reality view and "why" reasons *(building now)*

- **Trade ledger.** One record per round-trip trade, for both desks:
  - desk and strategy;
  - symbol and side;
  - entry, initial stop, exit and exit reason (target, stop, strategy exit, time, manual or flatten);
  - fees;
  - R multiple;
  - the position's worst and best excursion, where known;
  - open and close time;
  - the regime label at entry, if available.
- **Sources for the ledger:**
  - spot paper closed trades (already carry `r_multiple`);
  - testnet fills from the crypto journal, matched to their close, including exchange stop-outs that leave no journal row, read from Gate's position-close history (read-only).
- **$20 reality view per trade:** placeability at $20 (exchange contract or lot minimums), effective risk %, fee share of R, fee-gate verdict, and a $20 equity curve per strategy under the micro-mode limits.
- **"Why" reasons:** each autopilot lane shows why it didn't trade: no signal, a named filter, fee gate, risk rejection, held by `<strategy>`, warming up.
- **API and dashboard:** a per-strategy scorecard. See §4 for the fields.

### Slice 2: Per-strategy risk sleeves and auto-pause *(risk-officer sign-off)*

- **Sleeves.** Each strategy gets its own risk budget inside the desk limits. This is new optional config, read by the crypto risk loader. When the keys are absent, behaviour stays exactly as today.
- **Auto-pause.** A strategy that falls a set number of R below its peak, or whose expectancy is still negative after N trades, is paused (reduce-only) and journaled. Only the owner resumes it, from the dashboard.
- **Limits.** The risk manager still runs last and its limits cannot be loosened upstream.

### Slice 3: Shadow ledger

- **What it records.** Every signal that was not taken: filtered, fee-gated, risk-rejected, held by another strategy, or paused. Each is scored with triple-barrier labelling: target, stop or time limit, whichever is hit first, in R.
- **Filter attribution (deferred).** Strategy filters are combined inside `entry_permissions` and suppress a signal before any rejected row is written, so the first shadow-ledger PR scores only rejections downstream of the strategy: the fee gate, the research gate, risk rules and held-by-owner. Scoring "the raw trigger fired but filter X blocked it" needs a runner change (evaluate without filters, compare, journal `filter:<block>`) and is a later item. This is the evidence CLAUDE.md requires before a counter-case check is switched on. It shows, for each filter, the fee gate and the one-owner rule, the R of the trades it blocked.
- **No new signals.** The shadow ledger records hypothetical outcomes only.

### Slice 4: Control strategy (the "monkey test")

- **Design.** Random entries with the same stops, exits and size as the real strategies. It runs on testnet as its own lane.
- **Purpose.** It answers whether a strategy's entries add anything over its stops and exits. Every promoted strategy must beat it.
- **The rule still holds.** It is a strategy, so Rule 2 holds. It goes through the validator, and it trades only on testnet or paper.

### Slice 5: Cheaper execution and cost truth

- **Limit entries.** Optional limit (maker) entries with a timeout, with fill-rate tracking.
- **Costs per trade.** Slippage and fees are recorded against the backtest's assumptions; reconciliation lives on the scorecard.

### Slice 6: More strategy variety, through the normal pipeline

Candidates:
- a range-grid strategy with a hard range stop and capped levels that never adds to a loser, spot paper first;
- a 15-minute breakout, testnet only;
- a funding or crowding reversal strategy.

Each must pass validator → backtest with costs → walk-forward → stress test, and beat the starter baseline, before it reaches testnet (Rule 9). Each has at most 4 tunables.

### Slice 7: Research honesty

- Record every backtest and variant run as a trial.
- Report deflated Sharpe and the probability of backtest overfitting in the Research Lab.
- Add look-ahead and warm-up (recursive) checks to the validator.

### Later, needing an owner decision

- Regime-aware reduce-only routing in the desk head.
- An explore sleeve with discounted Thompson-sampling allocation on paper.
- A meta-labelling filter, which is ML at runtime, though not an LLM.
- On-chain trader research as an idea source.
- A shadow-follow benchmark.

## 4. Scorecard (per strategy, per desk)

| Group | Fields |
|---|---|
| Sample and results | Trades; expectancy (R); win rate; average win and loss (R); profit factor |
| Risk | Longest losing streak; max drawdown (R); worst and best excursion |
| Costs | Fee share of R; slippage against model |
| $20 view | Placeability rate at $20; $20 equity curve |
| Breakdowns and confidence | Regime breakdown; probabilistic Sharpe ratio; "needs about N more trades" (minimum track record length) |
| Status | Pause state and reason |

There is also a weekly review: one owner decision per strategy, journaled.

## 5. Rules fixed before results come in (owner to confirm the numbers)

| Rule | Proposal (owner decides) |
|---|---|
| Pause a strategy on testnet | Drawdown ≥ 10R from its peak, or expectancy < 0 after 40 trades |
| Promote to live at $20 | ≥ 50 trades; positive expectancy on the **$20 curve** after fees; ≥ 80% of trades placeable at $20; drawdown within micro-mode limits; beats the control strategy and the starter baseline |
| Tuning | Inside walk-forward only. Testnet judges, it never tunes |

## 6. Owner config decisions (config/crypto_risk.yaml is owner-only; agents never edit it)

These are starting points for the owner to judge, not changes agents make.

| Setting | Today | Proposal | Why |
|---|---|---|---|
| Testnet capital (`micro_mode.capital_cap_usdt`, or a dedicated testnet cap if Slice 1 adds one) | 20 | 1000 | A research book with room for many small trades. The $20 view models micro mode separately |
| `per_trade.risk_pct` | 0.5 | 0.25–0.5 | Many concurrent trades without a large drawdown |
| `exposure.max_open_positions` | 2 | 6–8 | The biggest throttle on sample size |
| `exposure.max_group_risk_pct` | 1.5 | 3.0 | Matches the higher concurrency; BTC/ETH/SOL stay one group |
| Sleeve size per strategy (Slice 2) | — | Equal share of 1,000, ≤ 1% open risk each | Strategies stop starving each other |
| Extra liquid perpetuals (`allowed_pairs`) | BTC, ETH, SOL | Owner's choice, no meme coins | More independent trades, less owner-blocking |
| Limit-order entries (Slice 5) | off | on for testnet and paper | Lower fees; measured fill rate |

## 7. Rollback note (crypto journal)

- **Change.** From the shadow-ledger PR on, crypto journal rows can carry `take_profit` and `execution_mode`.
- **Risk.** Code from before that PR reads journal rows strictly, so it would skip those rows as corrupt. Its "bar already processed" and position-owner checks would then miss them, and a duplicate testnet order could follow.
- **How to roll back past that PR:**
  1. Stop both autopilots.
  2. Flatten open testnet positions (Safety → Flatten).
  3. Move `runtime/crypto_journal.jsonl` aside.
- **After that PR.** Journal readers ignore unknown keys, so later rollbacks keep reading newer rows.

## 8. Phases and gates

| Phase | Length | Content | Gate |
|---|---|---|---|
| A. Execution proof | ≈ 2 weeks | Verified stops on every order, no orphaned positions, kill and flatten drills | Zero unprotected positions; every close reconciled in the ledger |
| B. Sample collection | As long as the numbers need | Sleeves, shadow ledger, control strategy and new candidates run together | Scorecards reach the §5 sample sizes |
| C. $20 check | — | Promotion decisions on the $20 curves | §5 promotion rule |
| D. Live at $20 | — | Only passing strategies | Owner's go |
