/**
 * 表示中の会話 ID を, Rex の進捗ボード (.zsh/bin/progress-board) 向けに書き出す TUI plugin。
 *
 * OpenCode の会話は共有サーバーが持つため, 外からはペインと会話を対応付けられない。
 * ペインごとに <state>/progress-board/opencode/<block id>.json へ { pid, sessionID } を置く。
 * 画面には何も描かない。Rex の外では何もしない。
 */
import { Plugin } from "@opencode/plugin/tui"
import { mkdirSync, renameSync, rmSync, writeFileSync } from "node:fs"
import { homedir } from "node:os"
import { join } from "node:path"

const INTERVAL_MS = 1000

export default Plugin.define({
    id: "me.progress-board",
    setup(context: any) {
        const block = process.env.REX_BLOCK?.replace(/^block:/, "")
        if (!block || !/^[\w-]+$/.test(block)) return

        const state = process.env.XDG_STATE_HOME || join(homedir(), ".local/state")
        const dir = join(state, "progress-board", "opencode")
        const file = join(dir, `${block}.json`)
        let written: string | undefined

        const sync = () => {
            try {
                const route = context.ui.router.current?.()
                const sessionID = route?.type === "session" ? route.sessionID : undefined
                const body = JSON.stringify({ pid: process.pid, sessionID: sessionID ?? null })
                if (body === written) return
                mkdirSync(dir, { recursive: true, mode: 0o700 })
                // 読む側が書きかけを見ないように置き換える
                writeFileSync(`${file}.tmp`, body, { mode: 0o600 })
                renameSync(`${file}.tmp`, file)
                written = body
            } catch {
                // 書けなくても OpenCode の動作には影響させない (次の回でやり直す)
            }
        }

        sync()
        const timer = setInterval(sync, INTERVAL_MS)
        const stop = () => {
            clearInterval(timer)
            rmSync(file, { force: true })
        }
        process.once("exit", stop)
        return () => {
            process.off("exit", stop)
            stop()
        }
    },
})
