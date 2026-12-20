# Dashboard redesign plan

The dashboard will be rebuilt so a normal person can run the trading desk without help. Setup becomes a guided wizard, risk is set in dollars with careful presets, and every result answers "did I make or lose money, and why" in plain English.

It is for the owner, a careful trader with a small account (about $100), and for anyone else who reviews the desk. Nobody should need the terminal, trading jargon or the code to use it. The work starts with a clickable mockup that the owner approves before anything is built.

## 1. What $100 and "minimal risk" really mean

This shapes the whole design, so the dashboard has to explain it clearly.

The smallest EUR/USD trade most brokers allow is 1,000 units. On that size, each pip of price movement is worth $0.10. Today's setting of 0.5% risk per trade means a maximum loss of $0.50 per trade on a $100 account.

Strategies use stops of 10 to 30 pips, so even the smallest trade risks more than that:

| Stop distance | Loss at the smallest trade size | Share of $100 |
|---|---|---|
| 10 pips | $1 | 1% |
| 20 pips | $2 | 2% |
| 30 pips | $3 | 3% |

**So at $100 and 0.5%, the desk refuses almost every trade.** That is the safety rule working: the trade is simply too big for the account.

There are three honest ways forward. This is the owner's money decision, and the dashboard shows it live:

1. **Practice on demo first** (recommended). Demo money costs nothing, so the $100 question can wait until a strategy has proven itself.
2. **Accept about 1–2% per trade** on the smallest size, with a tight daily stop (about $3) and a total stop (about $10).
3. **Use a broker or "cent account" that allows smaller trades** (100 units), so 0.5% becomes possible.

## 2. What is wrong with the dashboard today

- **It speaks developer.** Users see "risk_pct", "max_risk_per_currency_pct", "H4", "blocked_by_risk" and job IDs.
- **Settings is a raw list of 15 numbers** with no guidance. "INCREASE RISK" appeared when the owner only turned trading on, which is scary and misleading.
- **There is no first-time guidance.** You land on empty pages and have to guess the order of steps.
- **Results are tables of metrics,** not answers to "did this make or lose money, and is it better than doing nothing?"
- **It looks like an internal tool:** plain styling, weak visual hierarchy, few charts.

## 3. Design principles

1. **Plain words.** No jargon on screen. Where a trading word is unavoidable, a "?" next to it explains it in one sentence.
2. **Dollars first, percent second.** For example: "$0.50 (0.5%)".
3. **Safe by default.** The careful preset is pre-selected. Lowering risk is one click; raising it shows a before/after in dollars and asks for confirmation.
4. **One main action per page,** shown as the biggest button.
5. **Always say what to do next.** Every empty page and every error message tells you where to click.
6. **Show, don't list.** Money over time is a chart, trades are marks on the price chart, and status is a coloured light.

## 4. New layout and navigation

A left sidebar with plain names, a top bar with the account status, and pop-up notices for things happening in the background.

| Sidebar item | What it is for | Replaces |
|---|---|---|
| Home | "Am I OK?" at a glance, and what to do next | Overview |
| Get started | First-time setup wizard (can be re-run) | (new) |
| My money & risk | How much you can lose, in dollars | Settings → Risk |
| Strategies | Pick a strategy, test it, practise it | Strategies, Run |
| Results | What each test or practice run did | Decisions, Journal, Jobs |
| Market data | Is the price history complete? One update button | Data |
| Safety | Stop all trading / resume trading | System |

The top bar always shows the mode (Demo / Live), the account balance in dollars, and a status light: 🟢 Ready · 🟡 Needs attention · 🔴 Stopped.

## 5. Get started (first-run wizard)

Four short steps, each one screen:

1. **Your account.** "How much money is this account?" ($100) and "Demo or real money?" (Demo).
2. **How careful?** Choose Very careful / Careful / Standard. Each choice shows its limits in dollars for your balance (see section 7), plus the reality check from section 1.
3. **Market data.** One **Download** button with a progress bar and an estimated time.
4. **Try a strategy.** One **Test it** button on a recommended starter strategy, which lands on its results page.

The wizard can be re-run any time from Home.

## 6. Home

- **The status light and one sentence:** "Ready: practising on demo with careful limits."
- **Cards:**
  - balance and today's result in dollars
  - "Losses allowed today: $1.20 of $3 left" (a gauge)
  - "Down from your best: $2 of $10 allowed" (a gauge)
  - the latest result
- **"What to do next"**: a checklist until setup is complete (set limits → download data → test a strategy → start a practice run).
- **Recent activity** in plain sentences: "Downloaded EUR/USD Jan–Mar ✓" or "Test of London breakout finished: lost $4".

## 7. My money & risk

**Presets come first.** The numbers below are for $100 and scale with the balance:

| Preset | Max loss per trade | Per day | Per week | Stop everything when down |
|---|---|---|---|---|
| Very careful | $1 | $3 | $5 | $10 |
| Careful | $2 | $5 | $8 | $15 |
| Standard | $3 | $6 | $10 | $20 |

- **Every limit is a sentence:** "I can lose at most **$1** on one trade · **$3** in a day · **$5** in a week · if I'm down **$10** from my best, stop everything."
- **Custom values** use plain sliders under "Advanced": trades open at once, the news pause, the currency cap and the leverage cap.
- **Changing limits:**
  - Lowering risk needs a simple confirm.
  - Raising it shows a clear before/after in dollars and asks for a typed confirmation.
  - Turning trading on (setting the leverage cap) is explained as exactly that, not as "increasing risk".
- **A live reality check:** for example, "With $100, most strategies can't trade at $1 per trade: their stops are 10–30 pips, and the smallest trade risks $1–$3. Options: practise on demo, allow $2 per trade, or use a broker with smaller trades."
- **History:** every change with its time, before and after, kept on the same page. The live/demo switch is not here; it waits for M5.

## 8. Strategies and results in plain English

**Strategy cards**
- Name and a one-line idea, for example "Buys when the price breaks out of the morning range".
- The time frame in words ("checks every 15 minutes"), whether it can trade at your risk level, and the last test result.
- Two buttons: **Test on history** (fast, a backtest) and **Practice run** (a full simulation of the desk, a replay).

**Results page**
- **The headline:** "Over 3 months: **36 trades, +$4.10**. Best day +$3, worst day −$2. Better than doing nothing? **Yes / No**."
- **Charts:**
  - money over time, with the worst drop shaded
  - the price chart with each trade's entry, exit and stop marked
- **Trades:** a list of each trade in words ("Bought Tue 09:15, stopped out at a $1 loss").
- **Decisions:** why trades were taken or skipped, in plain words ("Skipped: the trade would have risked $2, more than your $1 limit").
- **Details:** a tab with the full statistics, for anyone who wants them.

**Activity**

Long tasks (downloads, tests) show as a progress pop-up and a small badge in the top bar. Their history lives under Results, with no separate Jobs page.

## 9. Market data and safety

**Market data**
- **One line per pair**, for example "EUR/USD: complete from 2015 to 2025 ✓", or "missing 12 days: Update".
- **Update** downloads what is missing and repairs bars automatically, so there is no separate rebuild button for the user.
- **A note:** a large download takes about an hour for 10 years, can be stopped, and continues from where it stopped.

**Safety**
- **A big red Stop all trading button** (one click, with a reason).
- **A Resume trading button**, shown only while stopped: you type CLEAR and give a reason.
- **What "stopped" means:** "No new trades. Open trades keep their stop-loss."
- **Safety log:** when trading was stopped and resumed, and why.

## 10. Look and feel

- **Component kit:** Mantine (React), for consistent cards, buttons, forms, sliders, pop-up notices, tooltips and dialogs. lightweight-charts stays for price charts; Mantine's charts are used for money over time and gauges.
- **Theme:** light and dark, one accent colour, green for gains and red for losses, and a calm grey palette everywhere else.
- **Type and spacing:** large readable numbers on cards, generous spacing, at most two font sizes per card.
- **States:**
  - loading placeholders instead of blank pages
  - every empty state explains what to do and has a button for it
  - errors in plain words with a "what to do" line
- **Works on a laptop and a phone screen** (the sidebar collapses).

## 11. Build plan

Each step is built by one agent, test-first, and ends with screenshots for the owner to review before the next step starts.

| Step | Delivers | Owner checks |
|---|---|---|
| 0. Mockup | Clickable mockup of Home, Get started, My money & risk and Results, with fake data | Is it clear? What's confusing? |
| 1. Foundation | Mantine, theme, sidebar layout, top bar with status light, Home page | Looks and navigation |
| 2. Setup and risk | Get started wizard, My money & risk with dollar presets and the reality check | Can set up from scratch without help |
| 3. Strategies and results | Strategy cards, plain-English results, money and price charts, activity pop-ups | Can test a strategy and understand the result |
| 4. Data and safety | Market data page with Update, Safety page, safety log | Can update data and stop or resume trading |
| 5. Usability pass | Walk through as a first-time user and fix every confusing moment | Final go/no-go |

The backend mostly stays as it is. The new pages reuse the existing API (jobs, risk settings, data status, runs, kill switch). The few additions are:
- the account balance in settings
- risk presets expressed in dollars
- a "can this strategy trade at my risk level?" check
- plain-English summaries of results

## 12. Decisions needed from the owner

1. **The $100 path:** practise on demo first (recommended), accept 1–2% per trade, or use a broker with smaller minimum trades?
2. **Presets:** are Very careful / Careful / Standard, with the dollar limits in section 7, the right three?
3. **Mockup first:** build the clickable mockup for review before step 1 (recommended)?
4. **Component kit:** Mantine (recommended), or another kit you prefer?
