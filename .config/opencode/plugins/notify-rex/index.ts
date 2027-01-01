import { Plugin } from "@opencode/plugin"

// サーバー側は何もしない。通知は ./tui (tui.tsx) が担当する。
export default Plugin.define({
    id: "me.notify-rex.server",
    setup() {},
})
