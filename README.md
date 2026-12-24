# OCI A1 Watch

Linux の cron から OCI CLI を呼び出し、VM.Standard.A1.Flex を最大1台作成するためのツールです。1回の実行につき作成要求は最大1回です。空きがなければ次の定期実行まで待ちます。Discord 通知は任意です。

## 導入

Python 3.11 以上、Bash、util-linux の flock、認証済みの OCI CLI を用意します。cron 実行ユーザーで対象リージョンと IAM 権限を確認してください。既存サブネット、対象 AD、A1 対応の Arm イメージ、SSH 公開鍵が必要です。

```bash
git clone https://github.com/oz-coden/oci-a1-watch.git
cd oci-a1-watch
umask 077
cp -n config.env.example config.env
chmod 600 config.env
nano config.env
bash run.sh
```

設定は1行1項目の KEY=value 形式です。シェル展開や行末コメントは使えません。Discord は標準の https://discord.com/api/webhooks/ で始まる URL を指定します。設定、鍵、ログ、状態ファイルをコミットしないでください。

初期値 DRY_RUN=1 では鍵の形式と既存 VM を確認し、作成を省略します。作成権限や空き容量は検証できません。初期構成は 2 OCPU、12 GB、ブート 50 GB です。対象コンパートメント内の A1 合計を 2 OCPU・12 GB までに制限します。テナンシ全体の使用量、ストレージ、料金は判定しません。[無料枠の条件](https://docs.oracle.com/en-us/iaas/Content/FreeTier/freetier_topic-Always_Free_Resources.htm)を確認してください。

## 定期実行

実際に作成する場合のみ DRY_RUN=0 に変更します。crontab -e で次の行を登録します。旧設定は置き換え、同じ対象に複数の監視を設定しないでください。

```cron
*/15 * * * * /bin/bash "$HOME/oci-a1-watch/run.sh" >> "$HOME/oci-a1-watch/watch.log" 2>&1
```

run.sh が排他制御を行います。ログの時刻は UTC です。

```bash
bash run.sh --status
tail -n 15 watch.log
bash run.sh --check-image
```

--status はローカル状態と watch.log 内の試行行数を表示します。--check-image は同じ OS・バージョンの最新候補を表示します。自動変更は行いません。

## 障害時の対応

- ready は待機中です。容量不足なら次回再試行します。429 では30分から最長6時間まで待機時間を倍増します。
- uncertain は作成結果が未確定です。タイムアウトやその他の作成エラーで再作成を止めます。cron を止め、OCI 側で作成済み・処理中の VM がないことを確認し、原因を解決した場合のみ .watch.json を退避して再開します。
- pending は受理済みで通知待ちです。次回は通知だけを再送します。応答消失時に通知が重複する場合があります。DRY_RUN は新規作成のみ制御します。
- done では以後の API 呼び出しを停止します。起動完了は OCI で確認し、cron 登録を削除してください。既存の同名 VM を発見した場合はその回の作成をスキップします。

状態はディレクトリ単位です。複数ホスト間の排他や厳密な一度限りの作成は保証しません。更新前には cron を止め、設定と状態を保全し、差分を確認して git pull --ff-only を実行してください。

## 開発

```bash
shellcheck run.sh
python3 -m unittest discover -s tests -v
```

テストでは OCI と Discord を模擬します。MIT License。継続的な保守の保証はありません。
