# AI Forex Trading Desk — Project Plan

Nov 17, 2026 · Ekene. The original is [plan.pdf](plan.pdf); this is a markdown copy for agents.

## Overview

A personal algorithmic forex trading desk through a broker's cTrader Open API (developed on the owner's Mac, deployed later to a Linux server). It copies how a trading firm works, runs on plain Python with no paid AI at runtime, and has one user, the owner.

- **Not a product.** No users, no sign-ups. A private side hustle that could grow.
- **The desk is algorithms, not AI agents:** a scraper-based news engine with a shock detector, macro/calendar/risk-mood/positioning scorers, strategies built from tested building blocks, a confluence score (bull case), a counter-case engine (devil's advocate), a rule-based desk head, and a risk manager with hard rules that has the final say.
- **Two separate teams:** Claude Code agents *build* the software; the algorithmic desk *runs* it. They never mix.
- **Copied from big firms:** discipline through systems, strict risk management, testing before trusting, fast information processing. Not their speed or scale.
- Claude builds most of the code; the owner tests the dashboard, gathers strategies, and makes the money decisions.

## Feasibility

| Dimension | Verdict | Notes |
|---|---|---|
| Technical | Very feasible | Proven Python libraries; owner is a Python developer |
| Cost | Very low | No AI models at runtime. Mac first (Docker), then a small Linux server. Free cTrader demo account; the cTrader Open API itself is free |
| Speed | Swing / slower intraday only | Decisions on 1H–4H bars (M15 for session strategies) |
| Financial | Unproven | Most retail forex accounts lose money; profit depends on strategies surviving out-of-sample, stress tests and demo |

Only money the owner can afford to lose goes in, and only after demo results hold.

## Architecture

Strategies propose, the desk filters, and only plain code with hard risk rules places orders.

| Component | How it works | Job |
|---|---|---|
| News engine | Scrapers + RSS (official sources first) → dedupe → currency tags → event lexicons → hawkish/dovish score | Directional bias from central banks; context |
| Shock detector | Headline bursts, severe keywords, unscheduled events, unusual price moves or spreads | Steps aside (half size or no new trades) |
| Macro scorers | Rate differentials, calendar surprises, risk mood (cross-market proxies), CFTC positioning | Bias filters, never trade originators |
| Quant desk + strategies | Indicators; strategies assembled from tested building blocks (YAML) | The only source of trade signals |
| Confluence (bull case) | Weighted score of views that agree with a signal | Case for the trade |
| Counter-case engine | 10 checks: trend against, too close to a level, overextended, wrong regime, news due, fundamentals against, correlated exposure, poor liquidity, strategy gone cold, historical base rate | Case against; hard vetoes and soft penalties. Each check must prove it improves results |
| Desk head | Fixed rules: veto → skip; otherwise net score → take / half size / skip | Final proposal |
| Risk manager | Deterministic code, runs last | Size, loss limits, exposure, news blackout, shock rule, kill switch |
| Execution | Plain code via the cTrader Open API (MT5 optional) | Places and verifies orders, always with a stop-loss |
| Journal + dashboard | SQLite + React | Every decision with bull and bear case, for learning and audit |

An optional LLM brain can plug in later behind the same interface, adopted only if a demo test shows it helps.

## Strategies

- **Building blocks:** 7 entry triggers, 7 filters, 4 stop types, 8 exits, each coded and tested once (catalogue in `strategies/PROMPT.md`).
- **Gathering:** paste `PROMPT.md` plus a transcript, article or idea into any chat LLM → save spec + config in `strategies/inbox/` → the validator checks them and lists missing blocks.
- **Starter pack:** Turtle breakout, EMA crossover, London breakout, Bollinger mean reversion, daily trend with carry (`strategies/baselines/`). Every new strategy must beat the best one on the same pair and timeframe.
- **Testing:** backtest with realistic costs → walk-forward on unseen data → red-team stress test (changed settings, random entries, doubled costs, unseen pairs, reshuffled trades) → demo → owner approval.

| Part | Library |
|---|---|
| Indicators | pandas-ta or TA-Lib |
| Backtesting | vectorbt |
| Tuning (inside walk-forward only) | Optuna |
| Broker | cTrader Open API, official Python SDK (native on Mac and Linux) |
| News ingestion | feedparser, trafilatura, selectolax, httpx |
| API + dashboard | FastAPI, React + lightweight-charts |

## Currency pairs

Start with EUR/USD alone (tightest spreads, deepest history, mainly a Fed-versus-ECB story, and a bad result points to the strategy). Add pairs one at a time.

| Stage | Pairs | Main drivers |
|---|---|---|
| 1 | EUR/USD | Fed, ECB |
| 2 | GBP/USD, USD/JPY | BoE; BoJ and US–Japan rate gap |
| 3 | AUD/USD, possibly XAU/USD | Commodities, China, risk mood. Gold needs wider stops, smaller size |
| Avoid | Exotics (e.g. USD/NGN) | Wide spreads, thin liquidity |

A strategy is re-tested on each new pair; a pair is added only after the current set holds up on demo; the risk manager caps total exposure per currency.

## Risk and guardrails

Hard limits in code that nothing else can override (values in `config/risk.yaml`).

- **Per trade:** 0.5% of the account (max 1%), stop-loss on every order.
- **Loss limits:** 2% daily (stop for the day), 5% weekly, 10% drawdown from peak triggers the kill switch.
- **News blackout:** no new trades around high-impact releases.
- **News shock rule:** severe alert blocks new trades on that currency; elevated halves size.
- **Currency exposure cap** across pairs.
- **Desk can only reduce** a strategy's trade, never enlarge it.
- **Kill switch:** dashboard button, command line and a file flag.
- **Overfitting defences:** walk-forward, at most 4 tunable settings, red-team stress tests, beat-the-baseline rule.
- **Promotion ladder:** backtest → demo → small real money → scale. The owner approves every step up.
- **Demo by default:** only the owner can switch to live.

## Roles

| Who | Does |
|---|---|
| Build team (Claude Code agents) | `pm` leads; `backend`, `frontend`, `quant`, `desk-engineer`, `devops` build; `qa`, `reviewer`, `risk-officer` check; `strategy-researcher` optionally reviews strategies. Never trades or analyses markets |
| The desk (algorithms) | Runs on the server. Proposes trades; the risk engine decides |
| Owner | Tests the dashboard at each milestone, gathers strategies, reads code sometimes, and makes the three decisions below |

Decisions that stay with the owner: (1) risk limits, (2) promotions, (3) pulling the plug.

## Sources

- Claude Code docs: Subagents, Settings
- TauricResearch/TradingAgents on GitHub and the TradingAgents paper (arXiv 2412.20138): reference design for the optional M8 LLM brain
