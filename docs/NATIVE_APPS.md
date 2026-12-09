# Native apps: App Store, Google Play and desktop installers

Althais already installs as a web app (PWA) from Chrome, Edge, Android and Safari ([DEPLOY.md](DEPLOY.md#installable-app-pwa-and-push-notifications)). That covers most clinics and costs nothing. Build store apps only when a customer needs one, for example:

- a device-management policy that only allows store apps;
- iPhone users who won't use **Add to Home Screen**;
- an IT department that wants a signed desktop installer.

Every option below wraps the **deployed URL** rather than copying the web app into the bundle. One server deploy then updates every app, and the apps keep no clinic data on the device.

## iOS and Android: Capacitor

[Capacitor](https://capacitorjs.com) produces a native iOS (Xcode) project and Android (Gradle) project around a system WebView.

1. Create a separate repo, e.g. `althais-mobile`. Don't add it to this one.
   ```bash
   npm init -y && npm i @capacitor/core @capacitor/cli @capacitor/ios @capacitor/android
   npx cap init Althais com.yourcompany.althais --web-dir www
   ```
2. Point the app at the deployed site in `capacitor.config.json`:
   ```json
   {
     "appId": "com.yourcompany.althais",
     "appName": "Althais",
     "webDir": "www",
     "server": { "url": "https://app.your-domain/ops", "allowNavigation": ["app.your-domain"] }
   }
   ```
   `www/` holds one fallback page that is shown if the server can't be reached. Use the same wording as `/offline`.
3. Run `npx cap add ios`, then `npx cap add android`.
4. Generate icons and splash screens from `static/favicon/android-chrome-512x512.png` and `static/pwa/maskable-512.png` with `@capacitor/assets`.

### Push in the native apps

Inside a native WebView, Web Push (`/api/ops/push/*`, VAPID) does not work. The apps need the native plugin instead:

- **Plugin:** `@capacitor/push-notifications`.
- **iOS:** delivers through APNs. It needs an APNs auth key (`.p8`) from the Apple Developer account.
- **Android:** delivers through Firebase Cloud Messaging. It needs a Firebase project and its `google-services.json`.
- **Server work (not built yet):**
  - an endpoint that stores a device's native token next to `ops_push_subscriptions`, with the same per-user and per-org rules;
  - a sender in `opsintel/pwa.deliver()` that sends through APNs/FCM for those rows.
- **Payload:** the same fixed sentence and `/ops#approvals/<id>` link as today. Never add clinic or patient details.
- **Opening the approval:** on tap, the plugin's `pushNotificationActionPerformed` event gives the link. Navigate the WebView to it.

## Desktop installer: Tauri or Electron

The PWA already installs on Windows, macOS, Linux and ChromeOS from Chrome or Edge. Build a desktop installer only if IT requires one.

| | Tauri | Electron |
|---|---|---|
| Size | ~5–15 MB (uses the OS WebView) | ~100 MB+ (bundles Chromium) |
| Rendering | WebView2 on Windows, WKWebView on macOS, WebKitGTK on Linux: small differences between them | Same Chromium everywhere |
| Language | Rust shell | Node.js shell |
| Auto-update | Built-in updater plugin | `electron-updater` |

**Recommendation: Tauri.** Althais is a plain web page, and a small download matters more than identical rendering everywhere. Its window loads `https://app.your-domain/ops`. Restrict navigation to that origin, and open other links in the system browser. On desktop, keep Web Push through the PWA, or use OS notifications through the shell.

**Signing:**

- **macOS:** sign with a Developer ID and notarise through the Apple Developer account (the same $99/yr membership).
- **Windows:** sign with a code-signing certificate from a certificate authority, which is bought separately and renewed yearly. Unsigned installers trigger SmartScreen warnings.

## What Apple needs to approve it

**Guideline 4.2, Minimum Functionality.** This is the main risk. Apple rejects apps that are "just a website in a wrapper". The iOS app should do things the website can't:

- **native push** for approvals (above);
- **Face ID / Touch ID** to unlock after the idle sign-out, e.g. with a biometric plugin, while keeping the server session timeout;
- **a native offline screen** and handling of no network;
- **opening approval links** from notifications into the right screen;
- optionally, a share-sheet or home-screen quick action for **Approvals**.

**For review**, prepare:

- **Demo account:** a working reviewer login on a demo organisation with synthetic data only, entered in App Store Connect → App Review Information.
- **Privacy policy URL** and the App Privacy ("nutrition label") answers. Althais collects account info (name, email) and a push token, and no health data on the device. It is used for app functionality only and not for tracking.
- **Account deletion:** if users can create accounts in the app, they must also be able to delete them in the app (guideline 5.1.1(v)). If accounts are only created by a clinic admin, say so in the review notes.
- **Sign in with Apple:** only required if the app offers third-party or social logins. Althais's own email and password logins don't trigger it.
- **No payments in the app:** subscriptions are billed to the clinic outside the app. Don't add purchase buttons or links to pricing inside the iOS app.
- **Distribution:** most customers are businesses, so consider **Custom Apps** through Apple Business Manager (private distribution to named organisations) or an **unlisted** App Store app. Both still go through review.

**Google Play** is less strict about wrappers. It still needs:

- a privacy policy;
- the Data safety form;
- a reviewer test account;
- target API level compliance.

Google can also distribute a PWA directly as a Trusted Web Activity (Bubblewrap). That is the cheapest Android route if native push isn't needed.

## Accounts and costs

| Account | Cost | Needed for |
|---|---|---|
| Apple Developer Program | **$99 per year** (organisation enrolment needs a D-U-N-S number) | App Store, TestFlight, APNs keys, macOS notarisation |
| Google Play Console | **$25 one-time** | Google Play (new personal accounts must pass closed testing before production) |
| Firebase (FCM) | Free | Android push |
| Windows code-signing certificate | Varies by certificate authority, yearly | Signed Windows installer (Tauri or Electron) |
| Mac to build iOS | Hardware or a cloud Mac | Xcode builds and uploads |

Prices as published by Apple and Google; check them before enrolling.
