# Install RollPrep on your Mac

[See the steps with screenshots](https://rollprep.com/install/) or follow them here. The same ZIP works on Apple silicon and Intel. The engine targets macOS 11 or later. You also need a version of Lightroom Classic that supports your Mac.

## Install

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

Open **Library → Plug-in Extras → RollPrep Help & Updates… → Check now**. Daily checks are optional. RollPrep won't install anything automatically.

Keep the old plugin until the new one works. In Plug-in Manager, note the current location, remove the entry and quit Lightroom. Move the old **RollPrep.lrplugin** into a separate folder named for its version. Put the new one in Pictures, reopen Lightroom, add it and try one photo. To roll back, remove the new entry and add the saved copy. Restart Lightroom if a menu item is missing.

## Remove

Select RollPrep in Plug-in Manager and click **Remove**. After quitting Lightroom you can move that plugin folder to the Trash. Existing catalog edits and collections stay in Lightroom. [Troubleshooting and undo](support.md)
