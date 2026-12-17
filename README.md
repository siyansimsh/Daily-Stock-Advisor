# Daily Stock Advisor

Daily Stock Advisor 是一套本地端台股 / 美股投資決策輔助系統。它會根據使用者的交易流水帳、目前持倉、現金水位、股價資料、技術指標與風險條件，產生每日股票篩選結果、個人化建議、Markdown / HTML 報告，並提供 Streamlit Dashboard 讓使用者用網頁查看資料。

本專案僅供個人研究、學習與投資決策輔助使用，不提供自動下單、券商 API 串接或代客交易功能。所有輸出僅供參考，實際交易須由使用者自行判斷並於券商平台手動執行。

## 功能特色

* 台股 / 美股價格更新
* 交易流水帳產生目前持倉
* 投資組合損益與權重分析
* Rule-based 股票篩選器（技術面）
* 財報 / 基本面評分（ROE、成長、槓桿、自由現金流、P/E、P/B、殖利率），與技術面各佔 50% 綜合評分
* 一鍵每日流程 `python -m src.main daily`，可交給排程器自動執行
* 個人化買進 / 加碼 / 持有 / 減碼 / 賣出 / 觀察建議
* 台幣 / 美元換算
* 每日 Markdown / HTML 中文報告
* Streamlit 本地互動式 Dashboard
* 風險提示與免責聲明

## 快速開始

以下指令以 Windows PowerShell 為例。

### 1. 建立虛擬環境

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

若 VS Code 仍顯示 `import pytest` 或套件無法解析，請確認已選擇：

```text
.venv\Scripts\python.exe
```

可在 VS Code 執行 `Python: Select Interpreter` 選取。

### 2. 設定投資組合參數

先複製公開範本，建立自己的本機設定檔：

```powershell
copy config\settings.example.yaml config\settings.yaml
```

再檢查並調整：

```text
config/settings.yaml
```

常用欄位：

| 欄位 | 說明 |
|---|---|
| `fx.USD_TWD` | 美元兌台幣匯率 |
| `portfolio.cash_twd` | 可用台幣現金 |
| `portfolio.cash_usd` | 可用美元現金 |
| `user.risk_profile` | 使用者風險偏好 |
| `user.stop_loss_pct` | 停損門檻 |
| `user.max_position_weight` | 單一持股最大權重 |
| `user.max_sector_weight` | 單一產業最大權重參考 |
| `user.min_cash_ratio` | 最低現金水位參考 |
| `screener.min_volume_ratio` | 量能條件門檻 |

### 3. 設定股票池

台股與美股股票池位於：

```text
config/universe_tw.csv
config/universe_us.csv
```

欄位格式：

```csv
ticker,market,name,sector
2330.TW,TW,台積電,semiconductor
AAPL,US,Apple,technology
```

### 4. 建立交易流水帳

先複製公開範本，建立自己的本機交易流水帳：

```powershell
copy data\transactions.example.csv data\transactions.csv
```

建議之後優先維護：

```text
data/transactions.csv
```

欄位格式：

```csv
date,ticker,market,side,shares,price,fee,tax,currency,sector,note
2026-06-04,2330.TW,TW,BUY,1000,600,0,0,TWD,semiconductor,台積電
2026-06-04,AAPL,US,BUY,5,180,0,0,USD,technology,Apple
```

注意：

* `side` 只允許 `BUY` 或 `SELL`
* `shares` 一律表示股數，不是張數
* 台股 1 張請填 `1000`
* 台股零股 10 股請填 `10`
* 若不想使用交易流水帳，也可以複製 `data/portfolio.example.csv` 後手動維護 `data/portfolio.csv`

## 每日執行流程

一鍵跑完整個每日流程（更新匯率、股票池、價格、財報指標、綜合評分、建議與報告）：

```powershell
python -m src.main daily
```

想用快取資料快速重跑（不重新抓價格與財報）：

```powershell
python -m src.main daily --skip-update
```

也可以分步執行，方便除錯：

| 指令 | 功能 |
|---|---|
| `build-portfolio` | 由 `transactions.csv` 產生 `portfolio.csv` |
| `build-universe` | 合併預設股票池、watchlist 與持倉，產生本機 universe 快取 |
| `update-data --force` | 更新台股 / 美股價格資料 |
| `update-fundamentals` | 更新財報 / 基本面指標快取 |
| `screen` | 產生技術面 + 基本面綜合篩選結果 |
| `recommend` | 產生個人化建議 |
| `generate-report` | 產生 Markdown / HTML 每日報告 |

報告輸出在 `reports/`，建議明細在 `data/recommendations.csv`。

## 分享給別人使用

每個人跑自己的一份，就有各自的分析；持股與設定檔都在 `.gitignore` 裡，不會被推上 GitHub。

### 方式一：用 GitHub Actions 自動產報告（不用開電腦）

> **隱私警告（重要）**：公開 repo 的 fork **無法**改成 private，fork 一定是公開的。即使持股放在 Secrets，產生的報告與 CSV artifact 仍可能包含個人持倉，而且能讀該 repo 的人就能下載 artifact。因此：
>
> * **公開 fork / 公開 repo**：只跑公開資料或範例，**不要**設定含真實持股的 secret。
> * **個人化報告（含真實持股）**：請用**獨立的私人 repo**（不是 fork），或留在本機執行。
>
> workflow 內建防護：公開 repo 若偵測到 `PORTFOLIO_CSV` / `SETTINGS_YAML` secret，會在執行前直接停止，不會產生報告。

公開版（不含個人持股）：

1. Fork 這個 repo，到 fork 的 **Actions** 分頁啟用 workflow（fork 的排程預設是關閉的）。
2. 不要設定 `PORTFOLIO_CSV` / `SETTINGS_YAML` secret；報告只含股票池候選，沒有個人持股段落。
3. 之後每天台北時間 07:30 自動執行，到 Actions 的該次執行頁面下載 `daily-report` artifact。也可以隨時用 **Run workflow** 手動觸發。

私人版（個人化報告）：

1. 建立一個新的 **private** repo，把本專案內容複製過去（例如 clone 本專案後 push 到你的私人 repo；不要用 fork，fork 無法設為 private）。
2. 在私人 repo 的 Settings → Secrets and variables → Actions 新增：
   * `PORTFOLIO_CSV`：你的 `data/portfolio.csv` 完整內容（格式見 `data/portfolio.example.csv`）
   * `SETTINGS_YAML`：你的 `config/settings.yaml` 完整內容（現金、停損、權重等）
3. 啟用 Actions 後，每天台北時間 07:30 自動執行，報告 artifact 只有能讀該私人 repo 的人能下載。請勿邀請不信任的人加入該 repo。

### 方式二：本機執行

照上面「快速開始」填好自己的 `config/settings.yaml` 與持股（`data/transactions.csv` 或 `data/portfolio.csv`），每天執行 `python -m src.main daily`；想自動化可用 Windows 工作排程器、cron 或其他排程工具定時執行。

### 隱私提醒

* `config/settings.yaml`、`data/transactions.csv`、`data/portfolio.csv` 與產生的報告都已列入 `.gitignore`，請勿強制加入版控。
* 分享報告給別人前，請先移除持股段落；股票池候選段落不含個人資料。
* 公開 repo / 公開 fork 的 Actions artifact 任何能讀 repo 的人都能下載，真實持股只應放在本機或獨立私人 repo。

## 啟動 Streamlit Dashboard

完成每日流程後，啟動本地網頁介面：

```powershell
streamlit run app/streamlit_app.py
```

預設會開啟：

```text
http://localhost:8501
```

Dashboard 頁面包含：

| 頁面 | 內容 |
|---|---|
| Dashboard | 總資產、台幣現金、美元現金、建議動作數量、主要風險 |
| Portfolio | `portfolio.csv` 與持倉摘要 |
| Recommendations | 依 BUY / ADD / HOLD / REDUCE / SELL / WATCH 分組 |
| Watchlist | 觀察名單與風險 |
| Report | 最新 Markdown / HTML 每日報告 |
| Transactions | `transactions.csv` 交易流水帳 |

Dashboard 只讀取本機資料檔案，不會修改資料、不會下單，也不會連接券商。

## Screenshots

### Dashboard

![Dashboard](docs/images/dashboard.png)

### Portfolio

![Portfolio](docs/images/portfolio.png)

### Recommendations

![Recommendations](docs/images/recommendations.png)

### Daily Report

![Daily Report](docs/images/daily_report.png)

> 截圖中目前顯示之資產、持倉市值、台幣現金、美元現金等數字皆為範例資料（sample data），非真實資料。

## 主要輸入與輸出

```text
config/settings.yaml
config/settings.example.yaml
config/universe_tw.csv
config/universe_us.csv
config/watchlist_tw.csv
config/watchlist_tw.example.csv
config/watchlist_us.csv
config/watchlist_us.example.csv
data/transactions.csv
data/transactions.example.csv
data/portfolio.csv
data/portfolio.example.csv
data/universe/universe_tw.csv
data/universe/universe_us.csv
data/prices/{ticker}.csv
data/screener_result.csv
data/recommendations.csv
reports/YYYY-MM-DD_daily_report.md
reports/YYYY-MM-DD_daily_report.html
```

## portfolio.csv

`data/portfolio.csv` 是目前持倉檔案，可由 `transactions.csv` 自動產生，也可以手動維護。

欄位格式：

| 欄位 | 說明 |
|---|---|
| `ticker` | 股票代號 |
| `market` | 市場，例如 `TW`、`US` |
| `shares` | 持有股數 |
| `avg_cost` | 平均成本，使用原幣別 |
| `current_price` | 最新價格，可由 `update-data` 更新 |
| `sector` | 產業分類 |
| `note` | 備註，可作為報告顯示名稱的備援來源 |

## 股票池與 Watchlist

預設股票池位於：

```text
config/universe_tw.csv
config/universe_us.csv
```

使用者可以新增本機自訂關注清單：

```powershell
copy config\watchlist_tw.example.csv config\watchlist_tw.csv
copy config\watchlist_us.example.csv config\watchlist_us.csv
```

`config/watchlist_*.csv` 不會提交到 GitHub，適合放個人的關注標的。欄位格式與 `config/universe_*.csv` 相同：

```csv
ticker,market,name,sector
```

執行：

```powershell
python -m src.main build-universe
```

系統會合併：

* `config/universe_*.csv`：預設股票池
* `config/watchlist_*.csv`：本機自訂關注清單
* `data/portfolio.csv`：目前持倉

並輸出本機快取：

```text
data/universe/universe_tw.csv
data/universe/universe_us.csv
```

`data/universe/*.csv` 是自動產生的本機快取，不會上傳 GitHub。若不執行 `build-universe`，系統仍會 fallback 使用 `config/universe_*.csv`。

## recommendations.csv

`data/recommendations.csv` 是個人化建議輸出。

重要欄位：

| 欄位 | 說明 |
|---|---|
| `ticker` | 股票代號 |
| `market` | 市場 |
| `name` | 名稱 |
| `shares` | 目前持股數 |
| `current_price_native` | 原幣現價 |
| `current_price_twd` | 台幣現價 |
| `market_value_twd` | 台幣市值 |
| `unrealized_pnl_pct` | 未實現報酬率 |
| `weight` | 投資組合權重 |
| `score` | 0 到 100 分的 rule-based 分數 |
| `signal` | 篩選訊號 |
| `action` | 個人化建議動作 |
| `suggested_quantity` | 建議股數 |
| `suggested_price_range` | 建議價格區間 |
| `reason` | 建議原因 |
| `risk` | 風險提示 |

`action` 可能為：

```text
BUY, ADD, HOLD, REDUCE, SELL, WATCH
```

## 每日報告

每日報告會輸出到：

```text
reports/YYYY-MM-DD_daily_report.md
reports/YYYY-MM-DD_daily_report.html
```

報告內容包含：

* 執行摘要
* 投資組合摘要
* 建議行動
* 新增買進候選
* 加碼候選
* 減碼 / 賣出候選
* 觀察名單
* 風險控制
* 免責聲明

## 專案結構

```text
.github/
  workflows/
    tests.yml
app/
  streamlit_app.py
config/
  settings.example.yaml
  universe_tw.csv
  universe_us.csv
  watchlist_tw.example.csv
  watchlist_us.example.csv
data/
  transactions.example.csv
  portfolio.example.csv
  universe/
  prices/
docs/
  images/
reports/
src/
  main.py
  indicators.py
  screener.py
  recommender.py
  report_generator.py
  transactions.py
  portfolio.py
tests/
```

## 測試

測試與開發環境建議安裝 dev requirements：

```powershell
python -m pip install -r requirements-dev.txt
```

執行完整測試：

```powershell
python -m pytest
```

若使用 `.venv`：

```powershell
.\.venv\Scripts\python.exe -m pytest
```

## 常見問題

### VS Code 顯示 `import pytest` 無法解析

通常是 VS Code 選到的 Python interpreter 沒有安裝 pytest。請執行：

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
```

然後在 VS Code 執行：

```text
Python: Select Interpreter
```

選擇：

```text
.venv\Scripts\python.exe
```

最後執行：

```text
Developer: Reload Window
```

### CSV 被顯示成 iverilog syntax error

這通常是 Verilog extension 誤把 `.csv` 當成 Verilog 檔案檢查。專案已在 `.vscode/settings.json` 指定 CSV/YAML 的檔案類型，若仍出現，請 reload VS Code 或在此 workspace 停用 Verilog lint。

### Streamlit 頁面沒有資料

請先執行每日流程：

```powershell
python -m src.main build-portfolio
python -m src.main build-universe
python -m src.main update-data --force
python -m src.main update-fundamentals
python -m src.main screen
python -m src.main recommend
python -m src.main generate-report
```

再重新整理 Streamlit 頁面。

### 開源版本沒有 settings.yaml 或 transactions.csv

這是正常的。`settings.yaml`、`transactions.csv`、`portfolio.csv` 會包含使用者個人資金、持倉或交易紀錄，因此不會放進 GitHub。請先複製範本：

```powershell
copy config\settings.example.yaml config\settings.yaml
copy data\transactions.example.csv data\transactions.csv
copy data\portfolio.example.csv data\portfolio.csv
```

再依照自己的現金水位、風險參數與交易紀錄修改本機檔案。

## 使用邊界與免責聲明

本系統僅作為個人研究、學習與投資決策輔助工具，不構成任何投資建議、招攬或保證獲利。股票投資具有市場風險，使用者應自行判斷並承擔投資結果。

本專案不提供自動下單、券商 API 串接、代客交易或保證獲利功能。

## License

This project is licensed under the MIT License. See [LICENSE](LICENSE).
