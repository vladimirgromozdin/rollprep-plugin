# Install RollPrep in Lightroom Classic

Choose [Windows x64](#windows-x64-beta) or [Mac](#mac). All you need is the plugin ZIP. Skip the **Source code** downloads on GitHub.

## Windows x64 beta

[Download RollPrep for Windows](https://github.com/vladimirgromozdin/rollprep-plugin/releases/download/v0.5.1-beta.1/RollPrep-0.5.1-beta.1-windows-x64.zip) for an Intel or AMD PC. The crop engine passed automated tests. I haven't tried it in Lightroom Classic on Windows or on an ARM PC.

The program that finds frame edges, `rollprep-engine.exe`, is unsigned. If Windows blocks it, stop and leave your security settings in place. [Report the warning](https://github.com/vladimirgromozdin/rollprep-plugin/issues/new?template=bug_report.yml) without including personal file paths or logs.

<details>
<summary>Check the Windows download (optional)</summary>

Open PowerShell in **Downloads** and run the following command.

```powershell
Get-FileHash .\RollPrep-0.5.1-beta.1-windows-x64.zip -Algorithm SHA256
```

Compare the result with the SHA-256 in the [Windows release notes](https://github.com/vladimirgromozdin/rollprep-plugin/releases/tag/v0.5.1-beta.1). If they differ, stop and [report it privately](../SECURITY.md).

</details>

1. In **File Explorer**, open **Downloads**. Right-click the ZIP and choose **Extract All**.
2. Move the whole **RollPrep.lrplugin** folder to **Pictures**. If the path contains `%` or `!`, choose another folder.
3. In Lightroom Classic, choose **File > Plug-in Manager > Add**. Select the **RollPrep.lrplugin** folder that contains `Info.lua`.
4. Look for **Installed and running** under **RollPrep (beta)**. Click **Done**.
5. [Try one negative](#try-one-negative) in a test catalog.

[Let me know how it went](https://github.com/vladimirgromozdin/rollprep-plugin/discussions). Did Lightroom load the plugin? Did the first crop miss an edge? Please include your Windows and Lightroom Classic versions. No need to share scans.

## Mac

[Download RollPrep for Mac](https://rollprep.com/RollPrep-0.5.0-mac.zip) or [follow the steps with screenshots](https://rollprep.com/install/#mac). The same ZIP works on Apple silicon and Intel Macs. You need macOS 11 or later and a version of Lightroom Classic that supports your Mac.

1. In Finder, open **Downloads**. Double-click the ZIP if you don't already see **RollPrep.lrplugin**.
2. In another Finder window, choose **Go > Home**. Drag **RollPrep.lrplugin** into **Pictures**. Leave it there so Lightroom can find it.
3. In Lightroom Classic, choose **File > Plug-in Manager > Add**. Select **RollPrep.lrplugin** in **Pictures** and click **Add Plug-in**.
4. Look for **Installed and running** under **RollPrep (beta)**. Click **Done**.
5. [Try one negative](#try-one-negative). If your Mac blocks the crop, [check the warning](#when-macos-cant-verify-the-helper).

## Try one negative

1. Select an uncropped scan with a bit of film showing on all four sides. Choose **Photo > Create Virtual Copy**.
2. Select only the virtual copy. Choose **Library > Plug-in Extras > Auto Crop Film Scans…**
3. Keep **Auto** and **No border** selected. Leave **Replace existing crops** off and click **Crop photo**.
4. When you see **Cropped 1 photo**, click **OK**. Press **R** to check all four edges. Drag a handle to adjust the crop.

If RollPrep skips the photo, try a negative with clearer edges. Very thin negatives can be tricky. Once you're happy with the crop, [try a whole roll](https://rollprep.com/guides/crop-film-scans-lightroom/#auto-crop).

## When macOS can't verify the helper

The first crop starts **rollprep-engine-native**, the program that finds frame edges. This beta doesn't have an Apple Developer ID signature or notarization. That's why macOS can block the first crop even when Lightroom says the plugin is running.

Use these steps for the **Apple could not verify** warning if you trust your copy from rollprep.com or the official GitHub release. **Stop if macOS reports damage, malware, or a risk of harm to your computer.** [Read Apple's advice](https://support.apple.com/en-us/102445).

1. Click **Done**. If Lightroom says **RollPrep couldn’t finish checking the frames**, click **OK**.
2. Open **System Settings > Privacy & Security**. Scroll down to **Security**.
3. Find **rollprep-engine-native** below **Allow applications from**. Leave that menu unchanged. Click **Allow Anyway** or **Open Anyway** beside the program.
4. Try the same crop in Lightroom. If macOS asks **Open “rollprep-engine-native”?**, click **Open Anyway**. If Lightroom timed out, run the crop again.

Can't find the button? Try a crop, click **Done** in the warning, and check Settings again. Keep the copy you have. A new download can trigger the same warning.

## Update or roll back

Choose **Library > Plug-in Extras > RollPrep Help & Updates… > Check now**. Daily checks are optional. RollPrep only checks for standard releases. To find the Windows beta, choose **View downloads**.

1. In **Plug-in Manager**, note where you installed the current copy, remove its entry, and quit Lightroom.
2. Save the old **RollPrep.lrplugin** in a separate folder named for its version.
3. Move the new **RollPrep.lrplugin** to **Pictures**, reopen Lightroom, and add it in **Plug-in Manager**.
4. Try one photo. If a menu item is missing, restart Lightroom.

To go back, remove the new entry from Plug-in Manager and add the saved copy.

## Remove

Select RollPrep in **Plug-in Manager** and click **Remove**. Quit Lightroom before deleting the plugin folder. Your edits and collections stay in Lightroom. [Undo a crop](support.md#undo-and-recovery).
