---
name: produce-episode
description: 企画から公開準備まで、番組 1 話分の制作を進める。工程の順序、人の承認、変更時の失効、並行作業を run_episode.py で管理する。
---

# 1 話分の制作を進める

公開用に要約したものです。番組ごとの演出方針と配信の設定は含めていません。

## 役割

- **AI**：企画、台本、演出など、判断と制作が必要な作業を行う。
- **プログラム**：順序、ハッシュ値、形式を検査し、状態を記録する。
- **人**：成果物を確認し、承認または差し戻しを決める。

AI とプログラムは、人の代わりに承認しない。`approve` は、人が実際に承認した記録があるときだけ使う。

## 進め方

```powershell
$R = "skills/produce-episode/scripts/run_episode.py"
python -X utf8 $R init --root . --episode-id <ID>
python -X utf8 $R step --run <run_dir>
python -X utf8 $R submit --run <run_dir> <STAGE> --out <slot>=<path>
python -X utf8 $R launch --run <run_dir> <STAGE> --expect <slot>=<path> -- <command>
python -X utf8 $R approve --run <run_dir> <GATE> --evidence <承認記録>
python -X utf8 $R reopen --run <run_dir> <STAGE> --reason <理由>
```

1. `step` で、今できる工程と承認待ちの工程を確認する。
2. 工程の作業を終えたら `submit` する。レンダリングなど長い処理は `launch` で実行する。
3. 承認待ちになったら成果物を人に見せ、その流れだけを止める。関係のない工程は続ける。
4. 承認されたら `approve` を記録し、`step` に戻る。

終了コード 2 は、依存する工程、承認、ファイルの場所のいずれかに問題があることを示す。回避せずに原因を直す。

## 変更があったとき

- 承認は、確認したファイルのハッシュ値と結びつく。内容が変わると `STALE` になり、承認し直しが必要になる。
- 上流の成果物が変わると、それを使う下流の工程も `STALE` になる。
- 影響を受ける工程だけをやり直す。承認済みのファイルは上書きせず、新しい版として保存する。

## 並行作業

依存関係と GPU、CPU の空き状況から、同時に進められる工程を選ぶ。詳しくは [parallel-production.md](references/parallel-production.md) を参照する。

## レンダリング

カメラの指定がない場面を、既定のカメラで補わない。レンダリング前に台本と実際のカメラを照合する。詳しくは [camera-render-contract.md](references/camera-render-contract.md) を参照する。

## 報告

検査していない項目は `PENDING` と書く。自動検査に通っただけの状態を、承認済みや公開可能とは報告しない。
