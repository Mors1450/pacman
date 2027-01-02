# PakMan Quant — Trading Research and Paper-Trading Specification

**Status:** Proposed implementation specification. Nothing in this document claims that trading features are implemented or profitable.

## Product goal

Add **PakMan Quant** as a research, analysis, strategy-testing and paper-trading subsystem inside PakMan. It should help a user understand markets, test hypotheses, measure risk and learn from reproducible experiments. It is not a profit promise, a signal-selling product, or an autonomous real-money trading bot.

The first release is **simulation only**. Do not connect a live brokerage account, submit real orders, move money, or enable unattended real-money execution. Any future proposal to add live brokerage capability must be a separate owner-approved design and legal/safety review, not an automatic extension of paper trading.

## Design principles

1. **Evidence before confidence:** every analysis shows its data source, timestamp, assumptions, uncertainty and limitations.
2. **Backtest before paper trade:** strategies must pass reproducible historical tests and out-of-sample checks before paper deployment.
3. **No guaranteed returns:** do not describe a strategy as profitable based only on in-sample results or a short winning streak.
4. **No look-ahead or leakage:** use point-in-time data; prevent future data, revised fundamentals, survivorship bias and train/test contamination from leaking into decisions.
5. **Costs matter:** model commissions, spread, slippage, market impact where feasible, borrow/funding costs where relevant, and realistic order fills.
6. **Risk-first:** the Risk Manager can veto a strategy or simulated order. A veto cannot be overridden by another agent or a language model.
7. **Simulation only:** paper orders must be clearly labelled and must never be sent to a broker or exchange.
8. **Auditable:** persist strategy versions, data snapshots/references, parameters, experiment runs, simulated orders, fills, decisions and model explanations.
9. **Resource-aware:** work on one ordinary PC first. Use small specialist models and deterministic Python/statistical code; cloud models are optional and remain subject to existing paid-call/privacy controls.
10. **Honest failure:** stale, missing, delayed, malformed or contradictory data must produce a visible warning or block, not a guessed price or fabricated result.

## Proposed subsystem

### 1. Market Data Engine
- Provider adapter interface for approved public/historical data APIs and locally stored datasets.
- Instrument metadata, exchange calendar, timezone and currency handling.
- OHLCV bars first; fundamentals/news only where licensing and provenance permit.
- Cache, rate limits, retries, freshness checks, schema validation and source attribution.
- Clearly distinguish real-time, delayed and end-of-day data.
- Never imply data is live when it is delayed or cached.

### 2. Research and Analysis
- Descriptive statistics, returns, volatility, drawdown, correlations and volume analysis.
- Common indicators as transparent calculations, not magic signals.
- News/fundamental summaries with source links and publication timestamps when those sources are available.
- Scenario analysis and explanation of what would invalidate a hypothesis.
- Every output separates observed facts, calculated metrics and model-generated interpretation.

### 3. Strategy Laboratory
- Versioned strategy definitions with explicit entry, exit, sizing, timeframe, instrument universe and assumptions.
- Deterministic Python strategy interface; no arbitrary model-generated code executed outside the existing code sandbox and approval controls.
- Strategy templates are educational starting points, not recommendations.
- Parameter search must disclose the number of trials to reduce overfitting and data-mining bias.

### 4. Backtesting Engine
- Reproducible runs with pinned data range, dataset version/hash, strategy version, parameters and engine version.
- Chronological train/validation/test splits; walk-forward evaluation where appropriate.
- Point-in-time universe and delisted assets where available.
- Realistic execution assumptions, fees, spread, slippage and fill constraints.
- Report total return, benchmark-relative return, volatility, Sharpe/Sortino with caveats, max drawdown, exposure, turnover, win/loss distribution, trade count and equity curve.
- Include baseline comparisons and sensitivity analysis.
- Reject or prominently flag insufficient samples, leakage, unrealistic fills, missing costs and poor out-of-sample performance.
- Never optimise on the final holdout set.

### 5. Paper Trading Simulator
- Virtual account with clearly fictional starting balance and configurable simulation settings.
- Simulated market/limit orders, partial fills and order lifecycle where the data source supports realistic simulation.
- Paper positions, cash, P&L, fees and portfolio exposure.
- Simulated order preview and risk checks before every paper fill.
- Clear persistent **PAPER / SIMULATION ONLY** labelling throughout the UI and exported reports.
- No live broker credentials, live order endpoints or money movement.

### 6. Risk Management
- Configurable paper-account limits: maximum position size, per-trade risk, daily loss, total drawdown, leverage prohibition by default, concentration and correlated exposure.
- Reject trades when prices/data are stale, risk limits are exceeded, the instrument is unsupported or required assumptions are missing.
- Stress tests and gap-risk warnings.
- Hard stop/pause control for the simulator.
- Risk checks implemented as deterministic code outside the LLM's authority.

### 7. Performance and Learning
- Compare predicted outcomes with realised paper outcomes.
- Track strategy performance by instrument, regime, timeframe and version.
- Detect degradation and automatically pause a paper strategy when configured thresholds are breached.
- Keep immutable experiment history; never silently rewrite past results.
- Learning may suggest parameter changes or new hypotheses, but every change creates a new version and must be retested from scratch.
- Distinguish model learning from strategy performance: a model becoming more confident is not evidence of a trading edge.

### 8. PakMan UI
A dedicated **Quant** workspace with:
- Overview: simulation status, data freshness, paper equity and risk warnings.
- Markets: watchlists, instrument details, charts and source timestamps.
- Research: analysis reports and cited news/fundamental material.
- Strategies: versioned definitions and assumptions.
- Backtests: run history, comparisons and downloadable reports.
- Paper Portfolio: simulated positions, orders, fills and P&L.
- Risk Centre: limits, breaches, pause/resume and audit trail.
- Learning Lab: hypotheses, experiment results and proposed next tests.

## Specialist agents

Agents should be bounded roles using PakMan's existing mission, tool-scope, Guardian and audit infrastructure. Do not create unbounded autonomous daemons.

- **Market Data Analyst:** validates sources, timestamps, calendars and data quality.
- **Market Researcher:** gathers public information and produces cited summaries.
- **Technical Analyst:** calculates indicators and descriptive market statistics.
- **Strategy Engineer:** proposes versioned hypotheses and deterministic strategy definitions.
- **Backtesting Analyst:** configures and reviews reproducible tests.
- **Risk Manager:** independently validates limits and can veto all simulated orders.
- **Paper Execution Agent:** operates only the simulator and cannot access live broker APIs.
- **Performance Auditor:** checks leakage, assumptions, costs, sample size and out-of-sample results.
- **Learning Coordinator:** proposes new experiments based on recorded outcomes; cannot approve its own strategy.

The Mission Director coordinates work but cannot override data-quality blocks, risk vetoes or simulation-only boundaries.

## Acceptance tests

At minimum:
- Stale, delayed, missing and malformed data are detected and labelled.
- Timezone, exchange calendar, split/dividend adjustment and currency handling are tested.
- A deliberately leaky strategy is detected or fails the leakage test.
- Future bars cannot influence historical decisions.
- Fees, spread and slippage change results as expected.
- Backtest results are reproducible from the same inputs and versions.
- Train/validation/test separation is enforced; holdout data is not used for tuning.
- A strategy with too few trades is flagged.
- Risk limits reject oversized, concentrated and loss-limit-breaching paper orders.
- Risk veto cannot be overridden by agent text or mission routing.
- Paper orders cannot reach network endpoints or credentials for a live broker.
- UI and exports always identify simulation results as paper trading.
- Stop/pause halts new paper orders and records the event.
- Model-generated code remains inside existing sandbox and approval controls.
- CI uses deterministic fixtures; no test requires a paid data subscription or live brokerage account.

## Delivery phases

**Q0 — Foundations:** data-provider interface, fixture datasets, schemas, freshness validation, audit records and Quant workspace shell.

**Q1 — Research:** watchlists, charts, descriptive statistics, transparent indicators and cited research summaries.

**Q2 — Backtesting:** deterministic strategy interface, realistic cost model, chronological splits, metrics, reproducibility and anti-leakage tests.

**Q3 — Paper trading:** virtual account, simulated orders/fills, portfolio accounting, risk limits, pause control and audit trail.

**Q4 — Evaluation and learning:** walk-forward tests, strategy comparisons, performance degradation detection and versioned experiment proposals.

Do not mark a phase complete until implementation, tests, UI, documentation and Windows CI evidence satisfy PakMan's existing definition of done. Record limitations and evidence in `docs/ASSESSMENT.md`; update the master blueprint only after checking its current numbering and coordinating with concurrent contributors.

## Explicit non-goals for the initial subsystem

- No live brokerage integration or real-money orders.
- No promises of income, returns or profitability.
- No unattended financial actions.
- No market manipulation, insider-information use, credential collection or evasion of provider restrictions.
- No giant model training requirement. Prefer local deterministic calculations, small models, caching and optional cloud assistance under existing privacy/budget rules.
