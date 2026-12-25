import Foundation

@main
enum PreviewCheck {
    static func main() {
        let key = UUID().uuidString
        let reference = UUID().uuidString
        func lookup(_ origin: String, _ ref: String, _ detailed: Bool = false) -> URLRequest? {
            Registration(origin: origin, userId: UUID().uuidString, key: key, consent: "", level: "")
                .request(reference: ref, detailed: detailed)
        }
        let server = "https://example.org"
        let request = lookup(server, reference, true)
        precondition(request?.url?.absoluteString == server + "/api/push/preview?detailed=true")
        precondition(request?.value(forHTTPHeaderField: "Push-Preview-Key") == key)
        precondition(lookup(server, reference)?.url?.query == nil)
        precondition(lookup(server, reference + "\r\n") == nil)
        precondition(lookup("http://example.org", reference) == nil)
        precondition(lookup("https://example.org@other.example.org", reference) == nil)
        precondition(lookup(server + "/other", reference) == nil)
        func preview(_ kind: String) -> Preview {
            Preview(kind: kind, botId: UUID().uuidString, botName: "Helper", replyText: "Hi\n\u{202e}there",
                    approvalTool: "Search", conversationTitle: "Updates", spaceId: UUID().uuidString)
        }
        precondition(preview("run.finished").message(detailed: false)?.body == "Finished working.")
        precondition(preview("run.finished").message(detailed: true)?.body == "Hi there")
        precondition(preview("approval.waiting").message(detailed: true)?.body.contains("Search") == true)
        precondition(preview("secret_input.waiting").message(detailed: true)?.body == "Needs private input.")
        precondition(preview("run.finished").message(detailed: true)?.head != nil)
        let space = UUID().uuidString
        let own = Preview(kind: "run.finished", botId: space, botName: "Your chats", replyText: "Hi",
                          approvalTool: nil, conversationTitle: nil, spaceId: space)
        precondition(own.message(detailed: true)?.head == nil)
        precondition(own.message(detailed: false)?.title == "Your chats")
        precondition(preview("unknown").message(detailed: true) == nil)
    }
}
