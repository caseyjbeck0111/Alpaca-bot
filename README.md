# Alpaca momentum bot

Once a week the bot ranks 16 ETFs by their 1-, 3- and 6-month returns. It holds
the top 4 of those trading above their 200-day average, up to $5,000 each, and
sells whatever drops out. If nothing qualifies, it holds cash. It trades the
Alpaca **paper** account only.

- `strategy.py`: the rules
- `backtest.py`: replays the rules on prices since 2019
- `bot.py`: places the trades (`--trade`; without it, it only previews)
- `.github/workflows/trade.yml`: runs it every Monday at 15:00 UTC

## Setup on GitHub
1. Create a **private** repository and upload these files, including the `.github` folder.
2. Settings → Secrets and variables → Actions → New repository secret. Add
   `APCA_API_KEY_ID` and `APCA_API_SECRET_KEY` with your Alpaca paper keys.
3. Actions tab → "Weekly trade" → Run workflow to try it. Leave the box
   unticked to preview, or tick it to trade.
