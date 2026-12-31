import Foundation
import Testing

@testable import JARVIS

struct InvitationTests {
    @Test func theQRCodeOfThePC() throws {
        let link = try #require(
            URL(
                string: "jarvis-fanmade://pair?name=DESKTOP-JARVIS&port=11437&code=ABCDEFGHJKMNPQRSTVWXYZ012"
                    + "&host=192.168.1.5&host=DESKTOP-JARVIS.local"))
        let read = try #require(Invitation(link: link))
        #expect(read.name == "DESKTOP-JARVIS")
        #expect(read.addresses == ["192.168.1.5", "DESKTOP-JARVIS.local"])
        #expect(read.port == 11437)
        #expect(read.code == "ABCDEFGHJKMNPQRSTVWXYZ012")
    }

    @Test(arguments: [
        "https://pair?code=ABC&host=192.168.1.5",
        "jarvis-fanmade://other?code=ABC&host=192.168.1.5",
        "jarvis-fanmade://pair?host=192.168.1.5",
        "jarvis-fanmade://pair?code=ABC",
    ])
    func linksThatAreNoInvitation(link: String) throws {
        #expect(Invitation(link: try #require(URL(string: link))) == nil)
    }

    @Test func whatSomebodyHasTyped() throws {
        let read = try #require(Invitation(address: " 192.168.1.5 ", code: "abcde-fghjk mnpqr-stvwx-yzoil"))
        #expect(read.name == "192.168.1.5")
        #expect(read.addresses == ["192.168.1.5"])
        #expect(read.port == Invitation.usualPort)
        #expect(read.code == "ABCDEFGHJKMNPQRSTVWXYZ011")
        #expect(Invitation(address: "192.168.1.5:12000", code: read.code)?.port == 12000)
    }

    @Test(arguments: ["", "192.168.1.5:", "192.168.1.5:x", "192.168.1.5:99999", "fe80::1"])
    func addressesThatAreNone(address: String) {
        #expect(Invitation(address: address, code: "ABCDEFGHJKMNPQRSTVWXYZ012") == nil)
    }

    @Test func aCodeIsNotCompleteYet() {
        #expect(Invitation(address: "192.168.1.5", code: "ABCDE-FGHJK") == nil)
    }

    @Test func thePCHasMoved() throws {
        let before = Invitation(name: "PC", addresses: ["192.168.1.5"], port: 1, code: "A")
        let now = before.found(at: "PC.local", others: ["192.168.1.9", "PC.local"])
        #expect(now.addresses == ["PC.local", "192.168.1.9"])
        #expect(now.name == "PC")
    }
}
