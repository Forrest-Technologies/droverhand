import Foundation

struct Registration: Decodable, Equatable {
    let origin, userId, key, consent, level: String

    func request(reference: String, detailed: Bool) -> URLRequest? {
        guard var parts = URLComponents(string: origin), parts.scheme == "https",
              parts.host != nil, parts.user == nil, parts.password == nil,
              parts.path.isEmpty, parts.query == nil, parts.fragment == nil,
              UUID(uuidString: key) != nil, (32...512).contains(reference.utf8.count),
              reference.allSatisfy({ $0.isASCII && ($0.isLetter || $0.isNumber || "-_=".contains($0)) })
        else { return nil }
        parts.path = "/api/push/preview"
        if detailed { parts.query = "detailed=true" }
        guard let url = parts.url else { return nil }
        var request = URLRequest(url: url)
        request.setValue(reference, forHTTPHeaderField: "Push-Reference")
        request.setValue(key, forHTTPHeaderField: "Push-Preview-Key")
        return request
    }
}

struct Preview: Decodable {
    let kind, botId, botName: String
    let replyText, approvalTool, conversationTitle, spaceId: String?

    private func clean(_ input: String?) -> String {
        let chars = (input ?? "").unicodeScalars.filter {
            !(0x202a...0x202e).contains($0.value) && !(0x2066...0x2069).contains($0.value)
        }
        let text = String(chars).split { $0.isWhitespace || $0.isNewline || $0.asciiValue.map { $0 < 32 || $0 == 127 } == true }.joined(separator: " ")
        return text.count > 140 ? String(text.prefix(139)) + "…" : text
    }

    func message(detailed: Bool) -> (title: String, body: String, head: Int?)? {
        guard UUID(uuidString: botId) != nil, let index = Int(botId.prefix(6), radix: 16),
              !clean(botName).isEmpty else { return nil }
        var body: String
        switch kind {
        case "run.finished":
            let reply = detailed ? clean(replyText) : ""
            body = reply.isEmpty ? "Finished working." : reply
        case "run.failed":
            let title = detailed ? clean(conversationTitle) : ""
            body = title.isEmpty ? "Couldn’t finish the run." : "Couldn’t finish “\(title)”."
        case "approval.waiting":
            let tool = detailed ? clean(approvalTool) : ""
            body = tool.isEmpty ? "Needs your approval." : "Needs your approval to use \(tool)."
        case "outreach.message": body = "Has an update for you."
        case "secret_input.waiting": body = "Needs private input."
        default: return nil
        }
        return (clean(botName), body, botId == spaceId ? nil : index % 3)
    }
}
