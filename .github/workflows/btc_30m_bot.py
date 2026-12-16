name: BTC 30m Event Signal

on:
  workflow_dispatch: {}

permissions:
  contents: write

concurrency:
  group: btc-30m-signal
  cancel-in-progress: false

jobs:
  run-btc-30m:
    runs-on: ubuntu-latest
    steps:
      - name: Checkout repo
        uses: actions/checkout@v4

      - name: Setup Python
        uses: actions/setup-python@v5
        with:
          python-version: "3.11"
          cache: "pip"

      - name: Install dependencies
        run: python -m pip install --upgrade pip && pip install ccxt pandas requests

      - name: Run BTC 30m scanner
        env:
          TELEGRAM_TOKEN: ${{ secrets.TELEGRAM_TOKEN }}
          DM_CHAT_ID: ${{ secrets.DM_CHAT_ID }}
          MIN_CONFIDENCE_PCT: "74"
          MIN_VOL_RATIO: "1.10"
          MIN_MOM_15M_PCT: "0.18"
          BTC_30M_COOLDOWN_MIN: "25"
        run: python btc_30m_bot.py

      - name: Save cooldown state
        run: |
          if [ -f .btc_30m_state.json ]; then
            git config user.name "github-actions[bot]"
            git config user.email "41898282+github-actions[bot]@users.noreply.github.com"
            git add .btc_30m_state.json
            if ! git diff --cached --quiet; then
              git commit -m "chore: update btc 30m signal state"
              git pull --rebase --autostash origin main
              git push origin HEAD:main
            fi
          fi
