// swift-tools-version: 5.9
import PackageDescription

let package = Package(
    name: "GouziApp",
    platforms: [.macOS(.v14)],
    targets: [
        .executableTarget(
            name: "GouziApp",
            path: ".",
            exclude: ["Package.swift"],
            swiftSettings: [
                .define("DEBUG", .when(configuration: .debug)),
            ]
        ),
    ]
)
