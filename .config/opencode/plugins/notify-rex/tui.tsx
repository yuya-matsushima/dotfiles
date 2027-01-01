/**
 * 応答の完了と質問を, 内容を本文に入れて Rex に通知する TUI plugin。
 *
 * OpenCode が Rex に送る状態報告は, 完了を含まず, 質問も固定文だけのため。
 * 会話は共有サーバーが持ち, 他のペインの会話のイベントも届きうるので,
 * このペインで表示中の会話だけを通知する。
 *
 * Rex は OpenCode の通知方式の問い合わせに応答しないため, .zshrc の
 * OPENTUI_NOTIFICATION_PROTOCOL で方式を指定している。
 */
import { Plugin } from "@opencode/plugin/tui"
import { basename } from "node:path"
import { clean, doneBody, questionBody } from "./message.ts"

export default Plugin.define({
    id: "me.notify-rex",
    setup(context: any) {
        // tmux を挟むと通知が Rex に届かない可能性がある
        if (process.env.TERM_PROGRAM !== "rex" || process.env.TMUX) return

        const sessions = context.data.session
        const rootOf = (id: string): string => {
            const parent = sessions.get(id)?.parentID
            return parent ? rootOf(parent) : id
        }
        const isShown = (id: string) => {
            const route = context.ui.router.current?.()
            return route?.type === "session" && rootOf(route.sessionID) === rootOf(id)
        }
        // サブエージェントが残っていれば, その結果を受けて応答が続く
        const hasRunningChild = (id: string) =>
            sessions.family(id).some((child: string) => child !== id && sessions.status(child) === "running")

        const notify = (body: () => string | undefined) => {
            try {
                const text = body()
                if (!text) return
                const title = `OpenCode · ${clean(basename(process.cwd()))}`
                context.renderer.triggerNotification(text, title)
            } catch {
                // 通知できなくても OpenCode の動作には影響させない
            }
        }

        const stops = [
            context.data.on("session.execution.succeeded", ({ data: { sessionID } }: any) =>
                notify(() => {
                    if (!isShown(sessionID) || rootOf(sessionID) !== sessionID) return
                    if (hasRunningChild(sessionID)) return
                    return doneBody(sessions.message.list(sessionID) ?? [])
                }),
            ),
            context.data.on("form.created", ({ data: { form } }: any) =>
                notify(() => (isShown(form.sessionID) ? questionBody(form) : undefined)),
            ),
        ]
        return () => stops.forEach((stop) => stop?.())
    },
})
