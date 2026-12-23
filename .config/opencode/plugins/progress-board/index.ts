import { Plugin } from "@opencode/plugin"

// サーバー側は何もしない。会話 ID の書き出しは ./tui (tui.tsx) が担当する。
export default Plugin.define({
    id: "me.progress-board.server",
    setup() {},
})
