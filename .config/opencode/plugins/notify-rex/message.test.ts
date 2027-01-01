// 実行: node --test .config/opencode/plugins/notify-rex/message.test.ts
import assert from "node:assert/strict"
import { test } from "node:test"
import { clean, doneBody, questionBody } from "./message.ts"

const assistant = (...texts: string[]) => ({
    type: "assistant",
    content: texts.map((text) => ({ type: "text", text })),
})

test("最後の応答の本文を使う", () => {
    const messages = [assistant("前の応答"), { type: "user" }, assistant("確認が", "終わりました"), { type: "user" }]
    assert.equal(doneBody(messages), "確認が 終わりました")
})

test("本文以外の内容は含めない", () => {
    const message = { type: "assistant", content: [{ type: "reasoning", text: "考え中" }, { type: "text", text: "完了" }] }
    assert.equal(doneBody([message]), "完了")
})

test("応答が無ければ定型文にする", () => {
    assert.equal(doneBody([]), "応答が終わりました")
    assert.equal(doneBody([{ type: "assistant" }]), "応答が終わりました")
})

test("120 文字で切る", () => {
    assert.equal(doneBody([assistant("あ".repeat(120))]), "あ".repeat(120))
    assert.equal(doneBody([assistant("あ".repeat(121))]), `${"あ".repeat(120)}…`)
})

test("改行・制御文字・; でシーケンスを壊さない", () => {
    assert.equal(clean("## 結果\n\n**a**;b\u001b]0\u0007c\u009cd"), "結果 a；b ]0 c d")
})

test("質問文を使い, 無ければ見出しと定型文の順に使う", () => {
    const fields = [{ title: "確認", description: "続けますか?" }, { title: "方式" }]
    assert.equal(questionBody({ title: "Questions", fields }), "続けますか? / 方式")
    assert.equal(questionBody({ title: "Questions", fields: [] }), "Questions")
    assert.equal(questionBody(undefined), "質問があります")
})
