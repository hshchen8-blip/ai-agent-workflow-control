# AI エージェント工程管理システム

**[紹介ページを見る](https://hshchen8-blip.github.io/ai-agent-workflow-control/)**　[English](README.en.md)

複数の AI エージェントとツールが進める作業を、工程の順序、検査、人の承認、変更時の失効で管理するシステムです。動画を生成する AI モデルではありません。一人で設計、開発した個人プロジェクトから、設計の要点が分かる部分を抜き出しました。

[![制作した番組のカバー画像](docs/assets/cover.jpg)](https://www.youtube.com/watch?v=RFxrKgq0-Yk)

実例として、日本語、英語、中国語のゲーム番組と MV の制作に使い、約 2 日（実働）で完成させました。企画から公開準備までの作業は AI が行い、人は確認と承認だけを行っています。画像から、完成した番組（YouTube、日本語版）を見られます。

## 作った理由

AI を使った開発の力を、実践で伸ばすためです。小さな試作では、工程の連携、作り直し、公開後の修正まで経験できません。そこで、多くの技術が必要な番組制作を題材に選びました。開発は Codex と Claude で進め、人が要件と合格の基準を決めています。

## 最初に見るところ

| 仕組み | コード |
|---|---|
| 工程の順序、承認、変更の検知を管理する | [`run_episode.py`](skills/produce-episode/scripts/run_episode.py) |
| 内容が変わると、古い承認を自動で失効させる | 同ファイルの `Run.refresh` |
| 並行できる工程を、GPU などの空き状況から選ぶ | [`plan_parallel_work.py`](skills/produce-episode/scripts/plan_parallel_work.py) |
| 使う情報を確定し、未確認の情報を次へ渡さない | [`validate_fact_freeze.py`](framework/runtime/validate_fact_freeze.py) |
| 台本を出典と照合する | [`validate_script_production.py`](tools/script_checks/scripts/validate_script_production.py) |
| 3 言語の音声の長さを文ごとにそろえる | [`trilingual_timing.py`](tools/release_control/trilingual_timing.py) |
| カメラを照合し、必要な部分だけをレンダリングする | [`camera_contract.py`](tools/camera_render/camera_contract.py) |
| 公開前に承認を照合し、二重投稿を防ぐ | [`ledger.py`](tools/release_control/ledger.py) |
| AI への作業指示 | [`SKILL.md`](skills/produce-episode/SKILL.md) |

## 動かす

Python 3.12 でテストを実行できます。

```
pip install -r requirements-dev.txt
python -X utf8 -m pytest
```

## 構成

```
framework/    制作状態の定義、情報の確定
skills/       AI の作業手順と、工程を管理するプログラム
tools/        台本の検査、レンダリングの管理、音声の長さ合わせ、公開の管理
docs/         紹介ページ
```

## 補足

- 仕組みが分かる部分だけを抜き出しています。3D モデルや音声などの素材、執筆ルール、配信先ごとの投稿処理は含めていません。
- `SKILL.md` と `ledger.py` は、公開用に要約または書き直したものです。
- 紹介ページの数値は、実際の制作記録から書き出したものです。
