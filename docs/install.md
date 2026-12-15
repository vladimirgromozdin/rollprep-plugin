# Install RollPrep in Lightroom Classic

## Windows x64 beta

Use an Intel or AMD x64 PC running Lightroom Classic. This build includes an unsigned native helper. Windows on ARM is untested. You don't need to install Python, Rust or any command line tools.

1. Get **[RollPrep-0.5.1-beta.1-windows-x64.zip](https://github.com/vladimirgromozdin/rollprep-plugin/releases/download/v0.5.1-beta.1/RollPrep-0.5.1-beta.1-windows-x64.zip)**. Skip the source code archives. To verify it, open PowerShell in the download folder, run `Get-FileHash .\RollPrep-0.5.1-beta.1-windows-x64.zip -Algorithm SHA256` and compare the value with the [release notes](https://github.com/vladimirgromozdin/rollprep-plugin/releases/tag/v0.5.1-beta.1).
2. In File Explorer, right-click the ZIP and choose **Extract All**. Move the entire **RollPrep.lrplugin** folder to a permanent local folder such as **Pictures**. Keep the files together. Avoid `%` and `!` in the installation path.
3. In Lightroom Classic choose **File → Plug-in Manager → Add**. Select the extracted **RollPrep.lrplugin** folder containing **Info.lua**. Look for **RollPrep (beta)** and **Installed and running**. Leave the helper in its **bin** folder.
4. Choose **Photo → Create Virtual Copy** for an uncropped scan in a test catalog. Select only that copy. Choose **Library → Plug-in Extras → Auto Crop Film Scans…**. Keep **Auto** and **No border**, leave **Replace existing crops** off and click **Crop photo**. In Develop press **R** and check the four edges.

If Windows blocks the helper, keep your security settings in place and stop. Check the source and checksum. [Report an installation problem](support.md) with the warning text and version numbers. Keep paths and logs private.

We'd like to hear about successful runs too. After one copy, try a few together. [Share feedback](https://github.com/vladimirgromozdin/rollprep-plugin/discussions) with your Windows and Lightroom Classic versions, whether the plugin loaded and how the first crop looked.

## Mac

[See the steps with screenshots](https://rollprep.com/install/) or follow them here. The same ZIP works on Apple silicon and Intel. The engine targets macOS 11 or later. You also need a version of Lightroom Classic that supports your Mac.

1. [Download RollPrep for Mac](https://rollprep.com/RollPrep-0.5.0-mac.zip). On [GitHub Releases](https://github.com/vladimirgromozdin/rollprep-plugin/releases/latest), choose **RollPrep-0.5.0-mac.zip**. The two **Source code** links are for developers.
2. In Finder, open **Downloads**. Double-click the ZIP if you don't already see **RollPrep.lrplugin**. Move that one item to **Pictures** in your home folder. Leave it there so Lightroom can find it.
3. In Lightroom Classic, choose **File → Plug-in Manager → Add**. Select **Pictures → RollPrep.lrplugin** and click **Add Plug-in**. Look for **RollPrep (beta)** and **Installed and running**. Click **Done**.
4. Select an uncropped scan in Library. Choose **Library → Plug-in Extras → Auto Crop Film Scans…**. Leave **Auto** and **No border** selected and click **Crop photo**. In Develop, press **R** to check the result.

## When macOS can't verify the helper

The first crop starts **rollprep-engine-native**, the program that finds frame edges. This beta hasn't been signed with an Apple Developer ID or notarized. macOS may ask you to approve it even if Lightroom says the plugin is running.

Continue only if you trust the copy from rollprep.com or the official GitHub release. **Stop if macOS reports damage, malware or that the file will harm your computer.** [Apple's advice](https://support.apple.com/en-us/102445)

1. If Apple says it **could not verify** the helper, click **Done**. If Lightroom reports a failed crop, click **OK**.
2. Open **System Settings → Privacy & Security**. Scroll to **Security**. Look for **rollprep-engine-native** under **Allow applications from**. Leave the general setting alone.
3. Click **Allow Anyway** or **Open Anyway** beside the helper. Confirm on your Mac if prompted.
4. Try the same crop in Lightroom. If macOS asks **Open “rollprep-engine-native”?**, choose **Open Anyway**. If Lightroom timed out, run the crop once more.

Can't see the button? Run one crop to trigger the warning, dismiss it with **Done**, then check Settings again. A new copy can prompt again. You don't need Terminal.

## Update or roll back

Open **Library → Plug-in Extras → RollPrep Help & Updates… → Check now**. Daily checks are optional. RollPrep won't install anything automatically. The checker looks for standard releases. Use **View downloads** for Windows betas.

Keep the old plugin until the new one works. In Plug-in Manager, note the current location, remove the entry and quit Lightroom. Move the old **RollPrep.lrplugin** into a separate folder named for its version. Put the new one in Pictures, reopen Lightroom, add it and try one photo. To roll back, remove the new entry and add the saved copy. Restart Lightroom if a menu item is missing.

## Remove

Select RollPrep in Plug-in Manager and click **Remove**. After quitting Lightroom you can delete that plugin folder. Existing catalog edits and collections stay in Lightroom. [Troubleshooting and undo](support.md)
