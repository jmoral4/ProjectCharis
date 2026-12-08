import Darwin
import Foundation

package struct PreviewOutput {
    package let reviewing: Bool
    package let outputPath: String?

    package init(_ arguments: [String]) throws {
        let usage = CoreError("Usage: CharisPreview [--review] [--] [output.png]")
        var reviewing = false, parsingOptions = true
        var path: String?
        for argument in arguments {
            if parsingOptions && argument == "--" { parsingOptions = false }
            else if parsingOptions && argument == "--review" {
                guard !reviewing else { throw usage }
                reviewing = true
            } else {
                let bytes = argument.utf8
                guard path == nil, !bytes.isEmpty, !bytes.contains(0), bytes.last != UInt8(ascii: "/"),
                      !parsingOptions || bytes.first != UInt8(ascii: "-"),
                      let leaf = bytes.split(separator: UInt8(ascii: "/")).last,
                      !leaf.elementsEqual(".".utf8), !leaf.elementsEqual("..".utf8) else { throw usage }
                path = argument
            }
        }
        self.reviewing = reviewing
        outputPath = path
    }

    package func write(_ png: Data, defaultDirectory: URL? = nil) throws -> URL {
        let destination = outputPath.map { URL(fileURLWithPath: $0, isDirectory: false) }
            ?? (defaultDirectory ?? FileManager.default.temporaryDirectory)
                .appendingPathComponent("charis-desktop-preview-\(UUID().uuidString).png", isDirectory: false)
        let parent = destination.deletingLastPathComponent()
        let directory = Darwin.open(parent.path, O_RDONLY | O_DIRECTORY | O_CLOEXEC)
        guard directory >= 0 else { throw CoreError("Cannot open the preview output folder.") }
        defer { Darwin.close(directory) }

        // A shared writable folder is safe for sibling staging only with sticky-bit protection.
        let folder = try metadata(directory)
        guard (folder.st_uid == getuid() || folder.st_uid == 0),
              folder.st_mode & 0o022 == 0 || folder.st_mode & mode_t(S_ISVTX) != 0 else {
            throw CoreError("Choose an output folder where other accounts cannot replace your files.")
        }
        let scratch = ".charis-preview-\(UUID().uuidString)"
        let fd = Darwin.open(parent.appendingPathComponent(scratch, isDirectory: false).path,
                             O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW | O_CLOEXEC, mode_t(0o600))
        guard fd >= 0 else { throw CoreError("Cannot create a private preview file.") }
        let file = FileHandle(fileDescriptor: fd, closeOnDealloc: true)

        // Pin cleanup and publication to the opened folder, even if an ancestor is renamed.
        var opened = stat(), named = stat()
        guard fstat(fd, &opened) == 0, fstatat(directory, scratch, &named, AT_SYMLINK_NOFOLLOW) == 0,
              opened.st_dev == named.st_dev, opened.st_ino == named.st_ino else {
            throw CoreError("The preview output folder changed during creation.")
        }
        var staged = true
        defer { if staged { unlinkat(directory, scratch, 0) } }
        let checked = try metadata(fd)
        guard checked.st_uid == getuid(), checked.st_nlink == 1, checked.st_mode & mode_t(S_IFMT) == mode_t(S_IFREG),
              checked.st_mode & 0o7777 == 0o600 else { throw CoreError("The preview file is not private.") }
        try file.write(contentsOf: png)
        try file.close()
        guard renameatx_np(directory, scratch, directory, destination.lastPathComponent, UInt32(RENAME_EXCL)) == 0 else {
            if errno == EEXIST { throw CoreError("The preview output already exists. Choose a new filename.") }
            throw CoreError("Could not publish the preview without replacing an existing file.")
        }
        staged = false
        return destination
    }

    private func metadata(_ fd: Int32) throws -> stat {
        let failure = CoreError("Cannot verify private preview permissions. Choose an output folder without an extended ACL.")
        guard let security = filesec_init() else { throw failure }
        defer { filesec_free(security) }
        var info = stat(), hasACL: Int32 = 0
        guard fstatx_np(fd, &info, security) == 0,
              filesec_query_property(security, FILESEC_ACL, &hasACL) == 0, hasACL == 0 else { throw failure }
        return info
    }
}
