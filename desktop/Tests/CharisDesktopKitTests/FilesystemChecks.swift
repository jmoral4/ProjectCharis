import CharisDesktopKit
import Darwin
import Foundation

enum FilesystemChecks {
    private static func expectRejection(_ operation: () throws -> Void) throws {
        do { try operation() } catch is CoreError { return }
        throw CoreError("Expected the filesystem or argument check to refuse the operation.")
    }

    static func run() throws {
        guard try CoreClient.stateDirectorySpelling("~/Library/Application Support/Charis///") == "~/Library/Application Support/Charis",
              try CoreClient.stateDirectorySpelling(".charis") == ".charis" else {
            throw CoreError("The lexical state check changed the named folder.")
        }
        for invalid in ["", "/", ".", "state/./", "../state", "state/sub/../", "state\0other"] {
            try expectRejection { _ = try CoreClient.stateDirectorySpelling(invalid) }
        }
        let review = try PreviewOutput(["--review"])
        guard review.reviewing, review.outputPath == nil else { throw CoreError("--review was consumed as a filename.") }
        for arguments in [["--review", "image.png"], ["image.png", "--review"]] {
            let options = try PreviewOutput(arguments)
            guard options.reviewing, options.outputPath == "image.png" else { throw CoreError("Preview argument order changed the output.") }
        }
        let literal = try PreviewOutput(["--", "--review"])
        guard !literal.reviewing, literal.outputPath == "--review" else { throw CoreError("Preview ignored the option terminator.") }
        for invalid in [["--unknown"], ["--review", "--review"], ["a", "b"], [""], ["a/"], ["a\0b"]] {
            try expectRejection { _ = try PreviewOutput(invalid) }
        }

        let manager = FileManager.default
        let root = URL(fileURLWithPath: manager.currentDirectoryPath, isDirectory: true)
            .appendingPathComponent(".charis-preview-check-\(UUID().uuidString)", isDirectory: true)
        guard mkdir(root.path, 0o700) == 0 else { throw CoreError("Cannot create the private preview check fixture.") }
        defer { try? manager.removeItem(at: root) }
        let contents = Data("fixture".utf8)
        let first = try review.write(contents, defaultDirectory: root)
        let second = try review.write(contents, defaultDirectory: root)
        guard first != second, first.deletingLastPathComponent().path == root.path,
              second.deletingLastPathComponent().path == root.path else { throw CoreError("Default previews must use fresh filenames.") }
        var info = stat()
        guard lstat(first.path, &info) == 0, info.st_uid == getuid(), info.st_mode & 0o7777 == 0o600,
              try Data(contentsOf: first) == contents else { throw CoreError("The published preview is not a private complete file.") }

        let named = try PreviewOutput([root.appendingPathComponent("named.png", isDirectory: false).path])
        let output = try named.write(contents)
        try expectRejection { _ = try named.write(Data("other".utf8)) }
        guard try Data(contentsOf: output) == contents,
              Set(try manager.contentsOfDirectory(atPath: root.path)) == [first.lastPathComponent, second.lastPathComponent, "named.png"] else {
            throw CoreError("Preview replaced an existing file or left staging data behind.")
        }
        let shared = root.appendingPathComponent("shared", isDirectory: true)
        guard mkdir(shared.path, 0o700) == 0, chmod(shared.path, 0o770) == 0 else {
            throw CoreError("Cannot configure the output folder fixture.")
        }
        try expectRejection { _ = try review.write(contents, defaultDirectory: shared) }
        let linked = root.appendingPathComponent("linked.png")
        try manager.createSymbolicLink(at: linked, withDestinationURL: first)
        try expectRejection { _ = try PreviewOutput([linked.path]).write(Data("modified".utf8)) }
        guard try Data(contentsOf: first) == contents,
              try manager.destinationOfSymbolicLink(atPath: linked.path) == first.path,
              try !manager.contentsOfDirectory(atPath: root.path).contains(where: { $0.hasPrefix(".charis-preview-") }) else {
            throw CoreError("A preview followed a destination link or stranded a staging file.")
        }
    }
}
