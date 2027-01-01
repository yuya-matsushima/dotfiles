const MAX_LENGTH = 120

// 制御文字はシーケンスを壊し, ; は OSC 777 の区切りと衝突するため置き換える。
export function clean(text: string): string {
    return text
        .replace(/[*`#]+/g, "")
        .replace(/[\u0000-\u001f\u007f-\u009f]+/g, " ")
        .replace(/;/g, "；")
        .replace(/ +/g, " ")
        .trim()
}

function shorten(text: string): string {
    const chars = Array.from(text)
    return chars.length > MAX_LENGTH ? `${chars.slice(0, MAX_LENGTH).join("")}…` : text
}

export function doneBody(messages: any[]): string {
    const last = messages.filter((m) => m?.type === "assistant").at(-1)
    const text = (last?.content ?? [])
        .filter((c: any) => c?.type === "text")
        .map((c: any) => c.text ?? "")
        .join(" ")
    return shorten(clean(text)) || "応答が終わりました"
}

export function questionBody(form: any): string {
    const text = (form?.fields ?? [])
        .map((f: any) => f?.description || f?.title || "")
        .filter(Boolean)
        .join(" / ")
    return shorten(clean(text || form?.title || "")) || "質問があります"
}
