# 晨報與深度策略週報交接 v2.0.0

## 狀態與權責

| 檔案 | 寫入端 | 使用方式 |
| --- | --- | --- |
| state/weekly_anchor.json | 週日定稿程序 | 晨報只讀。週中用記憶體套用限制。 |
| state/daily_exceptions.json | 晨報新增或更新 OPEN 項目，週日定稿程序消費及換週 | 每日以日期、類別、實體組成的鍵去重。週六完整凍結後再計分。 |
| state/observations/YYYY-MM-DD.json | 獨立觀測輸入 | 盤前或盤後由資料提供端交付。禁止把 LLM 產出的實得 R 或命中率當觀測值。 |
| archive/handoff/YYYY-Www/ | 週日定稿程序 | 保存前一版基準與已消費佇列。 |
| post_mortem_runs/YYYY-MM-DD/ | 週六覆盤程序 | 保存輸入、分數、錯題、週報和參數建議。 |

每日與每週程序要共用同一個持久工作目錄。上述運行狀態不進 Git，單獨的新 clone 不會含正式政策。日報與週報的 Python 入口分工搭配程序檔案鎖，不能防止另有作業系統寫入權的人直接改檔。交接檔須由可信帳戶管理。程式不連券商，不下單，不會自行排程。

### 初始狀態

從未核定過週基準時，晨報顯示 STALE ANCHOR、禁止新開多單，並將 QA_GATE_FAILURE 寫入保留的 v0 診斷佇列。v0 不得作為正式週基準。週日首次定稿後，診斷佇列放在原週次的 uninitialized 子目錄。已有基準但過期時，保留原參數，停止加碼並記錄失效。若既有佇列缺失、綁錯基準或格式不合法，停止送驗，保留原檔待核對。

## 離線重播 2026-W51

安裝 requirements-handoff.txt 後，在專案根目錄執行以下指令。測試固定使用台北時間，透過週日定稿與每日寫入程序在暫存目錄重建交接狀態，不讀寫正式 state/。

```powershell
python tests/test_handoff_w51.py
```

[週基準](tests/fixtures/2026-W51/state/weekly_anchor.json) 與 [三筆異常](tests/fixtures/2026-W51/state/daily_exceptions.json) 僅供測試，請勿複製到正式目錄。信用異常從 −1.86σ 更新到 −1.92σ 只發生在測試副本。PAIR-TW-02 模擬停損會讓晨報移除該組，週報沒有獨立成交資料時不計入績效。ORCL 證偽應在週報指標前顯示重評警示。

範例的三道紅線共需四項觀測值，分別為 US10Y_YIELD_PCT、TWII_CLOSE、TW_MARGIN_MAINT_RATIO_PCT 與 HYG_LQD_20D_ZSCORE。測試使用控制值。任一必要觀測缺漏時，即使基準仍有效也只減不加。60 日 Z 值不能替代 20 日 Z 值。

同一天的 VOL_CREDIT_SPIKE 依觀測期間分開更新。W51 的 20 日異常沿用 HYG_LQD，晨報新增的 60 日異常使用 HYG_LQD_60D。若舊版 60 日紀錄已占用 HYG_LQD，系統保留原鍵，將 20 日異常寫入 HYG_LQD_20D。兩筆均為 OPEN 時，週報議程會分列兩筆摘要。已消費或已撤銷的紀錄不得重開。另行觸發的 HARD_TRIGGER_BREACH 仍按紅線代號去重。

## 日間

依 [每日交接](POST_MORTEM.md) 執行取數、預算、撰稿與送驗。預算時只讀狀態，送驗和封存前重新核對並留下異常。依 [weekly_anchor.schema.json](schemas/weekly_anchor.schema.json) 解析週一至週五的配置、配對與事件。每一組 Pair 的代號、兩腿與價位須吻合，現價、10MA 回檔及 20 日突破分別對應 OPEN、LIMIT 及 BREAKOUT。ATR_1_5X 的計畫需另帶 ratio_atr14，驗證停損距離至少達 1.5 倍或週報指定的更高倍數。未核定及已結案的 Pair 從晨報移除。倉位上限的調整採相對百分比，例如上限 60% 調降 10% 得 54%。Z 值以核定門檻亮燈，原始行情快照保留當時的 1.5σ 基準。

每日已封存後，可執行以下命令更新當日異常；不改動早上的封存。交易日及切換時間採 Asia/Taipei。此入口只在週一至週五執行。

```powershell
python scripts/daily_handoff.py
```

觀測檔可省略。以下為虛構的欄位示例，ID 須與實際核定基準相符。

```json
{
  "date": "2026-12-16",
  "metrics": {"OAS": 310},
  "positions": {"PAIR-TW-02": {"ratio": 1.58, "manual_abort": false}},
  "falsifications": [
    {"house_view_id": "HV-A", "metric": "FCF", "value": -5, "operator": "LT", "threshold": 0}
  ],
  "prints": [
    {"brief_date": "2026-12-16", "actual_print": 0, "us10y_bps": 8, "spx_pct": -0.4}
  ]
}
```

- VIX 及 HYG_LQD 自取數器取得。其他紅線讀 metrics，次要條件與主要條件均須成立。缺少必要紅線觀測時鎖定只減不加。HARD_STOP 在該週維持保護。
- positions 只放已建立的部位及實際觀察到的退出比值。依週基準的進場及停損推算 R。此值用於交接，週報績效仍由獨立行情重算。未提供觀測就不臆測成交。
- prints 只能驗證已公布且有當週晨報封存的事件。傳導反向時，連結對應投資假說。財報門檻與實績由獨立資料端提供。沒有來源的事件不會自動生成。
- [daily_exceptions.schema.json](schemas/daily_exceptions.schema.json) 規定異常格式。相同鍵重跑只更新一筆，已消費或已撤銷的紀錄不能由晨報重開。

## 週末

週六執行 post_mortem_engine.py。OPEN 項目會列入強制議程，重大項目及需重評事件在最上方亮紅框，相關假說先列入證偽台帳。重播只使用 inputs.json 的當時版本。若週末有新增異常，須以新的 --out 重取並審閱，舊版分數無法消費新增項目。

週日以週報已核定的下一週完整基準、週六 scores.json 及選用的候選池定稿。以下指令的檔名與週次為使用示例。

```powershell
python scripts/weekly_handoff.py --approved ..\approved-W52.json --scores post_mortem_runs\2026-12-18\scores.json --weekly-id WEEKLY-2026-W51 --candidates ..\candidates.json
```

候選檔為陣列。每筆只含 pair、wins 與 trades，pair 使用週基準 active_pairs 的完整結構。先排除已結案的相同代號、相同兩腿及重複組合，再依歷史命中率、樣本數和代號排序。候選不足便留空並記入 notes。四週命中率低於 40% 時，對當次未套用覆盤的核定上限再乘 0.9。連續兩次停損洗盤時要求 ATR 停損。個別指標高誤報僅列為門檻檢討，調高全局門檻由核定基準決定。

換週前比對週六凍結的基準與異常。通過後將 OPEN 標為 CONSUMED，寫入週報 ID，歸檔，再啟用新基準及同 ID 空佇列。各檔以同目錄暫存檔及原子替換寫入。若中斷，重跑相同定稿命令以完成交接。日間流程遇到未完成的換版會停止。成功重跑不會清空新週異常。
