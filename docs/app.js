const main = document.querySelector("#main");
const locales = { ja: "ja-JP", en: "en-US", zh: "zh-CN" };
let locale = "ja";
let episode;

const l = (ja, en) => locale === "ja" ? ja : en;
const esc = (value) => String(value ?? "").replace(/[&<>"']/g, (char) => ({
  "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
})[char]);
const number = (value) => value == null ? "—" : new Intl.NumberFormat(locales[locale]).format(value);
const percent = (value, digits = 0) => new Intl.NumberFormat(locales[locale],
  { style: "percent", maximumFractionDigits: digits }).format(value);
const asDate = (value) => new Date(value.length === 10 ? value + "T00:00:00+09:00" : value);
const day = (value) => new Intl.DateTimeFormat(locales[locale],
  { timeZone: "Asia/Tokyo", month: "short", day: "numeric" }).format(asDate(value));
const section = (heading, content, intro = "") => `<section class="block"><h2>${esc(heading)}</h2>
  ${intro ? `<p class="intro">${esc(intro)}</p>` : ""}${content}</section>`;
const table = (heads, rows, name = "") => `<div class="table-wrap"><table class="${name}"><thead><tr>${heads.map((head) =>
  `<th scope="col">${esc(head)}</th>`).join("")}</tr></thead><tbody>${rows.join("")}</tbody></table></div>`;

const titles = () => ({
  overview: l("概要", "Overview"),
  workflow: l("ワークフロー", "Workflow"),
  tech: l("開発と技術", "Technology"),
  release: l("公開と集計", "Release and metrics"),
});

function header(title, description) {
  return `<header class="page-head"><h1>${esc(title)}</h1><p>${esc(description)}</p></header>`;
}

/* ---------- Cover ---------- */

// The video files are not part of this repository, so the cover links to one released episode.
const videoUrl = "https://www.youtube.com/watch?v=RFxrKgq0-Yk";

function cover() {
  return `<div class="player"><img src="assets/cover.jpg" width="1280" height="720" alt="${l("制作した番組のカバー画像", "Cover of an episode made with the system")}">
    <div class="player-bar"><a class="button" href="${videoUrl}" target="_blank" rel="noopener noreferrer">${
      l("完成した番組を YouTube で見る（日本語版）", "Watch the finished episode on YouTube (Japanese)")}</a></div></div>`;
}

/* ---------- Overview ---------- */

function overview() {
  const { release, render: rendered, patch } = episode;
  const days = Math.round(episode.workingHours / 24);
  const share = rendered.frames / rendered.baseline;
  const risks = [
    [l("内容が変わったのに、古い承認のまま進む", "Work moves ahead on an outdated approval"),
      l("承認を成果物のハッシュ値と結びつける。内容が変わると承認は自動で失効し、後の工程が止まる。",
        "Bind each approval to the file's hash. When the content changes, the approval lapses and later stages stop."),
      l(`${episode.lapsed} 回`, `${episode.lapsed} times`), l("台本の変更を検知して古い承認を取り消し、すべて承認し直した", "a script change cancelled an old approval, and a person approved again")],
    [l("言語が増えるほど、映像制作のコストが膨らむ", "Every added language multiplies render cost"),
      l("3 言語の音声を文ごとに 0.01 秒以内でそろえ、3D 映像を共用する。口の動きの完全な一致よりコストを優先した。",
        "Align all three voice tracks within 0.01 s per line and share one set of 3D frames. Exact lip sync was traded for cost."),
      percent(share), l(`のレンダリング量で 3 言語に対応（言語ごとに全編を作る場合との比較）。${number(rendered.frames)} フレーム`, `of the rendering that three separate versions would need: ${number(rendered.frames)} frames`)],
    [l("公開前後の修正で、全体を作り直す", "A late fix forces a full rebuild"),
      l("影響する区間だけを差し替え、承認済みの音声と MV には触れない。",
        "Replace only the affected frames and leave the approved audio and MV untouched."),
      percent(patch.frames / patch.total, 1), l(`だけを差し替えて配信先の審査に対応。${number(patch.frames)} フレーム`, `of the video replaced after platform review: ${number(patch.frames)} frames`)],
    [l("配信先ごとの手入力で、誤った版や設定のまま公開する", "Manual entry per platform publishes the wrong version or settings"),
      l("承認済みファイルのハッシュ値を照合してから、プログラムがフォームに入力し、入力結果を画面から読み取って照合する。公開ボタンは人が押す。",
        "Code checks each file against its approved hash, fills in the form and reads it back. A person presses publish."),
      l(`${release.tasks} 件`, `${release.tasks} posts`), l(`${release.platforms} つの配信先への投稿を同じ手順で管理`, `on ${release.platforms} platforms, managed with one procedure`)],
  ];
  const work = [
    [l("企画と台本", "Plan and script"), l("企画案を作り、情報源を確認し、3 言語の台本を書く", "Draft the plan, check sources and write scripts in three languages"), l("企画と台本を承認", "Approve plan and script")],
    [l("音声", "Voice"), l("3 言語の台詞を合成し、長さをそろえる", "Synthesize dialogue in three languages and align its length"), l("試聴して承認", "Listen and approve")],
    [l("3D 映像", "3D video"), l("動作とカメラを組み、レンダリングする", "Set up motion and cameras, then render"), l("映像を確認", "Review the footage")],
    [l("楽曲と MV", "Song and MV"), l("作詞、作曲、歌詞の同期、MV の制作を行う", "Write lyrics, generate songs, sync lyrics and render the MV"), l("選曲し、MV を承認", "Pick the song and approve the MV")],
    [l("公開と集計", "Release and metrics"), l("投稿を準備し、フォームに入力し、再生数を集計する", "Prepare posts, fill in forms and total the views"), l("内容を確認して公開", "Check and publish")],
  ];
  const skills = [
    [l("AI に仕事を任せる設計", "Designing work for AI"),
      l("作業を分け、手順と合格の基準を決めて AI に渡す。一度の指示で終わらせず、最後まで任せられる形にする。", "Split the work, then give AI clear procedures and acceptance criteria, so it can finish whole tasks rather than answer single prompts."),
      l(`${episode.skills} の Skill と、AI が毎回読む開発ルール`, `${episode.skills} Skills and a rule file that AI reads every time`)],
    [l("異なる技術をつなぐ実装", "Connecting different technologies"),
      l("文章、音声、3D、映像、Web の自動操作を、一つの流れとして動かす。", "Make text, voice, 3D, video and browser automation run as one pipeline."),
      l("Python、Blender、Remotion、音声と楽曲の生成モデル", "Python, Blender, Remotion, and voice and music models")],
    [l("品質を保って動かし続ける運用", "Running it without losing quality"),
      l("AI の出力をそのまま信じず、検査と承認を組み込み、変更があっても安全に進める。", "Build in checks and approvals instead of trusting AI output, so changes stay safe."),
      l(`${episode.stages} 工程の状態管理と ${episode.gates} か所の承認`, `${episode.stages} tracked stages and ${episode.gates} approval points`)],
  ];
  main.innerHTML = header(l("AI エージェントに制作を任せ、人は確認と承認だけを行う工程管理システム", "A workflow control system: AI agents do the work, people only review and approve"),
    l(`複数の AI とツールが進める作業を、工程の順序、検査、承認、変更時の失効で管理します。日・英・中 3 言語のゲーム番組の制作に使い、企画から公開準備までを約 ${days} 日（実働）で終えました。個人で設計、開発したプロジェクトです。`,
      `It controls work done by several AI models and tools through stage order, checks, approvals and automatic invalidation. I used it to make a gaming show in Japanese, English and Chinese, from planning to release preparation in about ${days} working days. I designed and built it on my own.`)) +
  `<div class="hero">${cover()}
    <dl class="scope">
      <div><dt>${l("実例：1 話分の成果物", "Example: output for one episode")}</dt><dd>${l(`番組 ${episode.episodes} 本、MV ${episode.mvs} 本`, `${episode.episodes} episodes, ${episode.mvs} MVs`)}<span>${l("番組は 3 言語 × 2 種類の画面比", "Episodes: three languages in two aspect ratios")}</span></dd></div>
      <div><dt>${l("公開実績", "Release")}</dt><dd>${l(`${release.platforms} つの配信先で ${number(release.views)} 回再生`, `${number(release.views)} views on ${release.platforms} platforms`)}<span>${l(`${day(release.date)}時点の合計`, `Total as of ${day(release.date)}`)}</span></dd></div>
      <div><dt>${l("管理体制", "Control points")}</dt><dd>${l(`人の承認ポイント ${episode.gates} か所`, `${episode.gates} human approval points`)}<span>${l(`制作を ${episode.stages} 工程に分けて管理`, `Production is split into ${episode.stages} tracked stages`)}</span></dd></div>
      <div><dt>${l("開発", "Development")}</dt><dd><a href="#tech">${l("Codex と Claude で開発", "Built with Codex and Claude")}</a><span>${l("設計、実装、テスト、修正", "Design, coding, tests and fixes")}</span></dd></div>
    </dl></div>` +
  section(l("なぜ作ったか：AI で開発する力を実践で伸ばすため", "Why I built it: to grow my AI engineering skills in practice"), `<div class="roles why">${skills.map(([title, text, built]) =>
    `<div><h3>${esc(title)}</h3><p>${esc(text)}</p><p class="built"><b>${l("形にしたもの", "What I built")}</b>${esc(built)}</p></div>`).join("")}</div>`,
    l("小さな試作では、工程間の連携や、作り直し、公開後の修正まで経験できません。そこで、多くの技術が必要で、結果を視聴者に公開する番組を題材に選び、企画から運用までを一人で通しました。",
      "Small prototypes don't teach you how stages connect, how to handle rework, or how to fix something after release. So I chose a show, which needs many technologies and goes out to a real audience, and took it from planning to operation on my own.")) +
  `<section class="compare"><div class="wrap">
    <h2>${l(`約 2 週間かかる制作を、約 ${days} 日に`, `About two weeks of work, done in about ${days} days`)}</h2>
    ${[[l("従来の方法で一人で作る場合", "One person, traditional methods"), l("約 2 週間（見積もり）", "About 2 weeks (estimate)"), 14, "before"],
      [l("このシステムで作る場合", "With this system"), l(`約 ${days} 日（実働）`, `About ${days} days (working time)`), days, "after"]].map(([name, time, count, kind]) =>
      `<div class="span ${kind}"><p>${name}<strong>${time}</strong></p><div class="days" aria-hidden="true">${"<i></i>".repeat(count)}</div></div>`).join("")}
  </div></section>` +
  section(l("この仕組みの価値", "Why it matters"), `<div class="roles two">
    <div><h3>${l("一人で多言語の番組を出す", "One person, three languages")}</h3><p>${l("脚本、声優、3D、音楽、映像編集、配信の担当を置かずに、確認する人が一人いれば番組を出せる。", "One reviewer can release a show without separate staff for writing, voice, 3D, music, editing and distribution.")}</p></div>
    <div><h3>${l("速くても品質を保つ", "Quality at speed")}</h3><p>${l(`音声 ${episode.voices} 本は人が試聴して承認し、完成版 ${episode.decodePassed} 本はすべて自動の再生検査を通過した。`, `A person approved all ${episode.voices} voice recordings, and all ${episode.decodePassed} final cuts passed the automated playback check.`)}</p></div>
  </div>`) +
  section(l("AI が作り、人が承認する", "AI makes, people review"), `<ol class="work">${work.map(([stage, ai, human]) => `<li><h3>${esc(stage)}</h3>
      <p class="ai"><b>${l("AI とプログラム", "AI and code")}</b>${esc(ai)}</p><p class="person"><b>${l("人", "Person")}</b>${esc(human)}</p></li>`).join("")}</ol>` +
    `<p class="note">${l("企画と文章は Claude、音声と楽曲は専用の生成モデル、レンダリングと検査は AI が動かすプログラムが担当します。", "Claude handles planning and writing, dedicated models generate voice and music, and AI-run programs render and check the output.")}</p>`) +
  section(l("品質を保つ 4 つの対策", "Four controls that protect quality"), `<div class="risks">${risks.map(([risk, action, figure, result]) =>
      `<article><p class="figure"><strong>${esc(figure)}</strong>${esc(result)}</p><h3><span>${l("防げるリスク", "Risk prevented")}</span>${esc(risk)}</h3><p>${esc(action)}</p></article>`).join("")}</div>`);
}

/* ---------- Workflow ---------- */

function workflowPage() {
  const owners = ["AI", l("プログラム", "Code"), l("人", "Person")];
  const steps = [
    [l("企画", "Plan"), l("話題を調べ、企画案を作る", "Research topics and draft the plan"), l("情報源を照合し、使う情報を確定する", "Check sources and lock the facts to use"), l("企画を承認", "Approve the plan")],
    [l("台本", "Script"), l("3 言語の掛け合いを書く", "Write the dialogue in three languages"), l("形式と、台詞の出典を検査する", "Check format and cited sources"), l("台本を承認", "Approve the script")],
    [l("音声", "Voice"), l("3 言語の台詞を合成する", "Synthesize dialogue in three languages"), l("文ごとの長さの差を 0.01 秒以内にそろえる", "Align each line within 0.01 s"), l("試聴して承認", "Listen and approve")],
    [l("3D 映像", "3D video"), l("動作とカメラの演出を決める", "Direct motion and cameras"), l("Blender でレンダリングし、フレームを検査する", "Render in Blender and check frames"), l("映像を確認", "Review the footage")],
    [l("楽曲", "Song"), l("歌詞を書き、曲の候補を生成する", "Write lyrics and generate candidate songs"), l("音源を検査し、歌詞のタイミングを合わせる", "Check audio and time the lyrics"), l("採用曲を選ぶ", "Pick the song")],
    ["MV", l("歌詞に合わせて演出を設計する", "Design visuals to match the lyrics"), l("歌詞のタイミングから映像を書き出す", "Render video from the lyric timings"), l("MV を承認", "Approve the MV")],
    [l("最終編集", "Assembly"), l("サンプルを選んで仕上がりを確認する", "Spot-check the result"), l("番組と MV をつなぎ、再生検査をする", "Join the show and MV, then check playback"), l("公開を許可", "Clear for release")],
    [l("公開", "Release"), l("入力画面の想定外の変化に対応する", "Handle unexpected changes in the forms"), l("承認済みの版を照合し、フォームに入力する", "Verify approved versions and fill in forms"), l("公開ボタンを押す", "Press publish")],
    [l("集計", "Metrics"), l("管理画面の数値を読み取る", "Read the dashboards"), l("形式をそろえて合計する", "Normalize and total the numbers"), l("作業なし", "No action")],
  ];
  main.innerHTML = header(titles().workflow, l("企画から集計までの流れを 9 段階にまとめました。AI が考えて作り、プログラムが決まった手順で処理と検査を行い、人が確認して承認します。",
    "The path from planning to metrics, grouped into nine steps. AI thinks and creates, code runs fixed procedures and checks, and a person reviews.")) +
  table([l("段階", "Step"), ...owners], steps.map(([name, ...cells]) => `<tr><th scope="row">${esc(name)}</th>${cells.map((cell, index) =>
    `<td data-owner="${esc(owners[index])}">${esc(cell)}</td>`).join("")}</tr>`), "swimlane") +
  section(l("進め方のルール", "Working rules"), `<ul class="plain">
    <li>${l("台本の承認後は、音声と 3D 映像、楽曲と MV の二つの流れを並行して進められます。", "After script approval, voice and 3D can run in parallel with song and MV.")}</li>
    <li>${l("人が差し戻すと、AI が直して再提出します。承認後に内容が変わると、承認は自動で取り消されます。", "When a person sends work back, AI revises and resubmits it. If approved content changes, its approval is cancelled automatically.")}</li></ul>`);
}

/* ---------- Technology ---------- */

function techPage() {
  const { skills, render: rendered } = episode;
  const person = l("人", "Person");
  const steps = [
    [l("要件とルールを決める", "Set requirements and rules"), person, "person",
      l("作りたいもの、守る条件、合格の基準を決め、AI が毎回読む AGENTS.md に残す。", "Decide what to build, the constraints and what counts as done. Keep them in AGENTS.md, which AI reads every time.")],
    [l("作業を Skill に分ける", "Split work into Skills"), "AI", "ai",
      l(`台本、音声、動作、MV、公開などの手順を ${skills} の Skill に分け、必要なものだけを読み込む。`, `Procedures for scripts, voice, motion, MVs and release live in ${skills} Skills. AI loads only what a task needs.`)],
    [l("実装し、動かして直す", "Build, run and fix"), "AI", "ai",
      l("コードを書き、実際に動かし、エラーや出力を見て直すところまでを続けて行う。", "AI writes code, runs it, reads the errors and output, and fixes the result in one loop.")],
    [l("検証して受け入れる", "Verify and accept"), l("プログラム + 人", "Code + person"), "person",
      l("自動テストと形式チェックを通し、見た目と音は人が確かめる。直した不具合は検査項目に加える。", "Automated tests and format checks run first. A person judges look and sound. Fixed defects become new checks.")],
  ];
  const layers = [
    [l("考える", "Think"), "Codex, Claude, Agent Skills", l("企画、台本、歌詞、演出、開発", "Planning, scripts, lyrics, direction and development")],
    [l("制御する", "Control"), "Python, JSON Schema", l("工程の順序、承認、入出力の形式を管理", "Stage order, approvals and data formats")],
    [l("生成する", "Generate"), "IndexTTS 2.5, Suno", l("3 言語の音声と楽曲", "Voice in three languages, and songs")],
    [l("映像にする", "Render"), "Blender, Remotion (React / TypeScript), FFmpeg", l("3D 番組、歌詞 MV、最終編集", "3D show, lyric MV and final edit")],
    [l("届ける", "Deliver"), l("ブラウザー自動操作, SQLite", "Browser automation, SQLite"), l("投稿フォームの入力、投稿状態の記録、再生数の集計", "Release forms, post tracking and view totals")],
  ];
  const ideas = [
    [l("AI の出力をそのまま使わない", "Never trust raw AI output"),
      l("AI の出力は決まった JSON 形式で受け取る。項目の不足や確認していない情報源の引用があれば、プログラムが次の工程に渡さない。", "AI output arrives as structured JSON. If fields are missing or a cited source is unknown, code refuses to pass it on.")],
    [l("3 言語を一つの映像で作る", "One set of footage for three languages"),
      l(`文ごとの長さを 48 kHz の音声サンプル単位で比べ、差を 0.01 秒以内にそろえる。同じ 3D 映像を使えるため、レンダリング量は ${percent(rendered.frames / rendered.baseline)} で済む。`, `Line lengths are compared in 48 kHz audio samples and kept within 0.01 s. All languages reuse the same 3D footage, which needs only ${percent(rendered.frames / rendered.baseline)} of the frames.`)],
    [l("動かない背景は 1 回だけレンダリング", "Render still backgrounds once"),
      l("カメラが固定のカットは、背景を 1 枚、人物を連番でレンダリングして重ねる。全画面の素材が出る区間は 3D を省く。", "For fixed cameras, render one background and layer the characters over it. Skip 3D while full-screen footage is shown.")],
  ];
  main.innerHTML = header(titles().tech, l("番組だけでなく、制作の仕組みそのものも AI と開発しました。開発では人が要件と合格の基準を決め、Codex と Claude が設計、実装、テスト、修正を進めます。",
    "AI helped build the production system itself, not just the show. A person sets requirements and acceptance criteria. Codex and Claude handle design, coding, tests and fixes.")) +
  section(l("AI との開発の進め方", "How development with AI works"), `<ol class="timeline flow">${steps.map(([title, owner, tone, text]) =>
    `<li><h3>${esc(title)}</h3><span class="owner ${tone}">${esc(owner)}</span><p>${esc(text)}</p></li>`).join("")}</ol>`) +
  section(l("システム構成", "System architecture"), `<ol class="layers">${layers.map(([role, tools, use]) =>
    `<li><h3>${esc(role)}</h3><strong>${esc(tools)}</strong><p>${esc(use)}</p></li>`).join("")}</ol>`) +
  section(l("技術的な工夫", "Engineering decisions"), `<div class="roles">${ideas.map(([title, text]) =>
    `<div><h3>${esc(title)}</h3><p>${esc(text)}</p></div>`).join("")}</div>`) +
  section(l("承認を自動で失効させるコード", "Code that lapses an approval"), '<pre id="gate-code" tabindex="0"></pre>',
    l("承認したときのファイルのハッシュ値と、今のハッシュ値を比べます。一つでも違えば承認を STALE（失効）にし、後の工程を止めます。",
      "It compares the file hashes stored at approval with the current ones. Any difference marks the approval STALE and stops later stages."));
  fetch("data/gate_code.txt").then((response) => {
    if (!response.ok) throw new Error("Code unavailable.");
    return response.text();
  }).then((code) => {
    const target = document.querySelector("#gate-code");
    if (target) target.innerHTML = `<code>${esc(code)}</code>`;
  }).catch(() => { document.querySelector("#gate-code")?.closest("section").remove(); });
}

/* ---------- Release and metrics ---------- */

function releasePage() {
  const { release } = episode;
  const code = l("プログラム", "Code");
  const steps = [
    [l("投稿データを作る", "Build the posts"), code,
      l(`承認済みの動画、カバー、投稿文を照合し、配信先ごとの ${release.tasks} 件に展開する。`,
        `Match approved videos, covers and copy, then expand them into ${release.tasks} platform-specific posts.`)],
    [l("フォームに入力する", "Fill in the forms"), `${code} + AI`,
      l("ファイル、タイトル、公開設定を入力し、画面から読み取って照合する。画面が想定と違うときは AI が対応する。",
        "Enter files, titles and settings, then read them back to verify. AI steps in when a form looks different than expected.")],
    [l("公開する", "Publish"), l("人", "Person"),
      l("内容を確認し、公開ボタンを押す。", "Review the post and press publish.")],
    [l("再生数を集計する", "Total the views"), `AI + ${code}`,
      l("管理画面を読み取り専用で確認し、指標の形式をそろえて合計する。取得できない値は 0 と区別する。",
        "Read the dashboards without changing anything, normalize the metrics and total them. Missing values stay distinct from zero.")],
  ];
  const tone = (owner) => owner === l("人", "Person") ? "person" : owner.includes("AI") ? "ai" : "code";
  main.innerHTML = header(titles().release, l("投稿の準備から再生数の集計までを、AI とプログラムが行います。人は内容を確認し、公開ボタンを押すだけです。",
    "AI and code do everything from preparing posts to totalling views. A person only checks the content and presses publish.")) +
    `<ol class="timeline flow">${steps.map(([title, owner, text]) =>
      `<li><h2>${esc(title)}</h2><span class="owner ${tone(owner)}">${esc(owner)}</span><p>${esc(text)}</p></li>`).join("")}</ol>` +
    section(l("1 話分の結果", "Result for one episode"), `<p class="total">${l(
      `${release.platforms} つの配信先で、合計 <strong>${number(release.views)}</strong> 回再生`,
      `<strong>${number(release.views)}</strong> total views on ${release.platforms} platforms`)}</p>
      <p class="note">${l(`${day(release.date)}時点。動画 ${release.videos} 本の合計です。`, `As of ${day(release.date)}, across ${release.videos} videos.`)}</p>`);
}

/* ---------- Routing ---------- */

const pages = { overview, workflow: workflowPage, tech: techPage, release: releasePage };

function render() {
  const route = location.hash.slice(1);
  const page = Object.hasOwn(pages, route) ? route : "overview";
  const name = l("AI エージェント工程管理システム", "AI agent workflow control");
  document.documentElement.lang = locale;
  document.title = name;
  document.querySelector(".brand").textContent = name;
  document.querySelector("#sections").innerHTML = Object.keys(pages).map((item) =>
    `<a href="#${item}" ${item === page ? 'aria-current="page"' : ""}>${esc(titles()[item])}</a>`).join("");
  pages[page]();
}

document.querySelectorAll("[data-ui]").forEach((button) => button.addEventListener("click", () => {
  locale = button.dataset.ui;
  document.querySelectorAll("[data-ui]").forEach((item) => item.setAttribute("aria-pressed", String(item === button)));
  if (episode) render();
}));
window.addEventListener("hashchange", () => {
  if (!episode) return;
  render();
  scrollTo(0, 0);
});
fetch("data/episode.json").then((response) => {
  if (!response.ok) throw new Error("Could not load the case study.");
  return response.json();
}).then((data) => {
  episode = data;
  render();
}).catch(() => {
  main.textContent = "データを読み込めませんでした。ページを再読み込みしてください。 / Could not load the data. Reload the page.";
}).finally(() => main.setAttribute("aria-busy", "false"));
