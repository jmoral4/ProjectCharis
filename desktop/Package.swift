// swift-tools-version: 6.0
import PackageDescription

let package = Package(
    name: "CharisDesktop",
    platforms: [.macOS(.v14)],
    products: [
        .executable(name: "CharisDesktop", targets: ["CharisDesktop"]),
        .executable(name: "CharisProbe", targets: ["CharisProbe"]),
        .executable(name: "CharisPreview", targets: ["CharisPreview"]),
        .executable(name: "CharisChecks", targets: ["CharisChecks"]),
    ],
    targets: [
        .target(name: "CharisDesktopKit"),
        .executableTarget(name: "CharisDesktop", dependencies: ["CharisDesktopKit"]),
        .executableTarget(name: "CharisProbe", dependencies: ["CharisDesktopKit"]),
        .executableTarget(name: "CharisPreview", dependencies: ["CharisDesktopKit"]),
        .executableTarget(name: "CharisChecks", dependencies: ["CharisDesktopKit"], path: "Tests/CharisDesktopKitTests"),
    ]
)
