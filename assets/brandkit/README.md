# DroverHand Brand Kit · v1.0

**Intelligence in motion.** — The AI Bot Agent Framework.

This production asset kit is an original vector reconstruction of the selected Driver Bot D and identity-board concepts. The cyan-to-blue-to-purple D, trailing bars, dark visor and smiling robot are retained. Geometry and typography are deliberately simplified; not a pixel-identical trace.

## Start here

- Open `DroverHand-Brand-Guidelines.pdf` for the identity, usage, palette, typography and size guidance.
- `01-logos/`: outlined, scalable SVGs and transparent PNGs. Suffix **dark** means for dark surfaces (white shell/wordmark), **light** means for light surfaces (deeper gradient and navy outline). **black**/**white** are single-ink marks with genuine transparent visor cutouts.
- `02-app-icons/`: square opaque and rounded transparent app icon variants, SVG masters, from 16 to 1024 px. Use the compact version at 16–32 px, the full version at 48 px and above (use compact in cramped settings).
- `03-platforms/`: install-ready asset folders; integrate in your codebase using the notes below.
- `04-avatar/`: standalone robot profile avatar, including SVG and PNGs.
- `05-design-tokens/`: import the CSS variables or consume the JSON palette; use Manrope if installed or licensed from your chosen font provider. The wordmark already has outlines, so it does not need a font installation.
- `06-guidelines-and-qa/`: actual-size legibility sheet, validation report and source notes.

## Integration

**iOS:** copy AppIcon.appiconset into Assets.xcassets. This is a default full-color source, not a special tinted/dark appearance or Icon Composer project. iOS applies its own corner mask.

**macOS:** use DroverHand.icns for desktop packaging, or copy AppIcon.appiconset into Assets.xcassets. The iconset folder is also supplied for conversion with Apple tooling.

**Windows:** set DroverHand.ico as the executable or application icon. Includes 16, 20, 24, 32, 40, 48, 64, 128 and 256 px PNG frames.

**Android:** merge res/ into app/src/main/res. In the application manifest set `android:icon="@mipmap/ic_launcher"` and `android:roundIcon="@mipmap/ic_launcher_round"`. The v26+ resources use separate foreground and background; v33+ adds a monochrome themed layer. Density-specific layers use 108dp artboards. Legacy fallback is included.

**Web:** deploy the files in web/ together at your public root. Use head-snippet.html; merge site.webmanifest into your actual manifest, preserving application-specific settings such as start_url and scope. Update paths if deploying elsewhere. General and maskable PWA images are separate.

## Limitations

The kit was validated by rendering and inspecting images, decoding icon containers, checking catalog dimensions and testing mask safe-zone geometry. Real look-and-feel on every device, Xcode/Android Studio builds, package signing and store review were not performed. App/project metadata and identifiers remain yours to configure. No trademark clearance was conducted.
