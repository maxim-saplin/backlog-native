// Stand-ins for the two Pi packages the extension imports, so it runs offline under plain Node.
export const stubs = {
  "@earendil-works/pi-ai": "export const uuidv7 = () => 'uuid-test';",
  "@earendil-works/pi-coding-agent": `
    export const convertToLlm = (m) => m;
    export const serializeConversation = (m) => m.map((x) => x.text).join("\\n");
    export const estimateTokens = (m) => Math.ceil((m.text ?? "").length / 4);`,
};
