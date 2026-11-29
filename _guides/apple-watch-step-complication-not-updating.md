---
layout: guide
title: "Apple Watch step complication not updating: why, and fixes"
description: Third-party step complications on Apple Watch refresh on a system budget, not per step. Here is why yours can lag and which settings to check.
lede: watchOS schedules background refreshes rather than running them on a timer, and a watch app with a complication on the active face gets at most about four background refreshes an hour, so the count on your watch face can trail the app. Tapping a complication opens most apps, and Apple's WatchKit documentation notes that an app can update its state when you launch it in the foreground.
ct: guide-comp-not-updating
date: 2026-11-28
sources:
  - https://developer.apple.com/documentation/watchkit/using-background-tasks
  - https://developer.apple.com/documentation/healthkit/hkhealthstore/enablebackgrounddelivery(for:frequency:withcompletion:)
  - https://developer.apple.com/documentation/widgetkit/keeping-a-widget-up-to-date
  - https://support.apple.com/en-us/108320
  - https://support.apple.com/guide/watch/extend-the-battery-life-apd422aaa391/watchos
  - https://support.apple.com/guide/watch/add-complications-to-the-watch-face-apd8d0b9c582/watchos
  - https://support.apple.com/en-us/108779
  - https://support.apple.com/guide/iphone/control-access-to-information-in-apps-iph251e92810/ios
  - https://support.apple.com/guide/watch/restart-applewatch-apd521a8a902/watchos
  - https://support.apple.com/guide/watch/whats-new-apdb93ea3872/watchos
  - https://apps.apple.com/us/app/pedometer/id712286167
  - https://apps.apple.com/us/app/duffy-steps-complication/id1207581673
---

## The short answer

A third-party step complication updates on a watchOS background refresh budget rather than on every step. Background refresh is a request, not a timer, so the watch face can keep showing an earlier count between updates.

In our testing, a watch app with a complication on the active face gets at most about four background refreshes an hour, matching Apple's HealthKit documentation on background delivery, which gives a watchOS app four updates or background app refresh tasks an hour while it has a complication on the active watch face. Spread evenly across an hour, four updates average one every 15 minutes, though watchOS controls the actual timing.

Seeing a watch-face count trail your latest steps by several minutes can happen during normal watchOS scheduling. To check for a newer count without waiting, tap the complication. Apple's [complications guide](https://support.apple.com/guide/watch/add-complications-to-the-watch-face-apd8d0b9c582/watchos) says tapping a complication opens most apps, and Apple's [background tasks documentation](https://developer.apple.com/documentation/watchkit/using-background-tasks) notes that an app can still update its state when you launch it in the foreground, even if it receives no background tasks.

If the count on your face stays unchanged or looks wrong, work through the checks below.

## Why watchOS holds the number back

Refreshing apps in the background uses battery power, as Apple notes in its [battery guide](https://support.apple.com/guide/watch/extend-the-battery-life-apd422aaa391/watchos), so watchOS rations background work. Apple's WatchKit background tasks documentation describes how the system schedules those tasks:

- **A refresh is a request, not a timer.** An app requests a background refresh with a preferred date. watchOS tries to run it no earlier than that time, and may defer or throttle it depending on the watch's state.
- **Scheduled refresh time depends on an active-face complication.** Under WatchKit's scheduled background refresh rules, an app must have a complication on the active watch face for watchOS to allocate background execution time.
- **Low battery or tight system conditions can pause tasks.** Even when an app has budget left, Apple says watchOS does not trigger background tasks when battery is low or system conditions are poor.
- **High-priority activities can throttle background work.** Apple lists exercising and navigating as examples during which watchOS may throttle background execution.

Apple advises developers not to expect every scheduled task to run and to build a foreground fallback when throttling occurs.

## Why Apple Health adds its own delay

Step apps such as Pedometer++ and Duffy read step data from Apple Health. In its HealthKit background delivery documentation, Apple states that HealthKit wakes an app when samples of a subscribed type are saved or deleted, caps step-count background delivery at hourly on iOS, and applies an hourly maximum to most data types on watchOS. In our testing, step-count background delivery is capped at hourly on both iOS and watchOS, whatever frequency an app asks for.

Apple's HealthKit documentation also says those watchOS background updates share the same four-per-hour budget as background app refresh tasks.

Some apps read the watch's pedometer directly too. Duffy's version history notes that it reads the watch pedometer directly for more accurate and frequent complication updates. [Tallyfoot](STORE_URL), our free app, reads steps from Apple Health and your devices' motion sensors, shows the higher of Apple Health's total and your watch's live pedometer, asks watchOS for an update about every 15 minutes, and updates right away when you open it. A direct pedometer reading can give an app a newer count when it runs, while watchOS still decides when background refreshes happen.

## Fixes to try, in order

1. **Tap the complication.** Per Apple's complications guide, tapping a complication opens most apps, letting you compare the app's count with the watch face and giving an app that refreshes on launch a chance to update in the foreground. If the app shows more steps than the face, background scheduling delay is one possible explanation.
2. **Check Low Power Mode.** Apple's [Low Power Mode page](https://support.apple.com/en-us/108320) says complications update less frequently and background app refresh happens less often while it is on. On Apple Watch, open Settings, tap Battery, and check Low Power Mode (or press the side button for Control Center and tap the battery percentage). Low Power Mode turns off automatically at 80% charge unless you turned it on for a set number of days.
3. **Check Background App Refresh.** On Apple Watch, open Settings, tap General, then tap Background App Refresh to check the watch-wide switch and individual app switches. Apple's battery guide notes that apps with complications on the current watch face continue to refresh even when their Background App Refresh setting is off.
4. **Check Health access.** Per Apple's [Health data page](https://support.apple.com/en-us/108779), open Health on iPhone, tap your Profile button, and tap Apps under Privacy. Tap your step app, if it is listed, and turn on the health categories you want it to track, such as Steps.
5. **Check Fitness Tracking for the watch.** On the same Apple Health data page, Apple says that if Health does not track steps or other information, open Health on iPhone, tap your Profile button, tap Devices, tap your Apple Watch, then tap Privacy Settings and turn on Fitness Tracking.
6. **Check Motion & Fitness access.** On iPhone, go to Settings > Privacy & Security > Motion & Fitness. Apple's [iPhone privacy guide](https://support.apple.com/guide/iphone/control-access-to-information-in-apps-iph251e92810/ios) says this list shows apps that requested access. If your step app appears there, make sure access is on.
7. **Restart your watch and iPhone.** Per Apple's [restart guide](https://support.apple.com/guide/watch/restart-applewatch-apd521a8a902/watchos), if something is not working right, try restarting your Apple Watch and its paired iPhone. On the watch, press and hold the side button until the sliders appear, tap the power control, and drag Power Off; hold the side button again until the Apple logo appears to turn it back on. You cannot restart Apple Watch while it is charging.

If your Apple Watch and iPhone show different step totals, see [Why do Apple Watch and iPhone show different step counts?]({{ "/guides/apple-watch-vs-iphone-steps" | relative_url }}).

## iPhone widgets have a budget too

Step widgets on the iPhone Home Screen and Lock Screen also operate under a daily refresh budget. Apple's [WidgetKit documentation](https://developer.apple.com/documentation/widgetkit/keeping-a-widget-up-to-date) states that a frequently viewed widget typically receives 40 to 70 refreshes over a 24-hour period, roughly every 15 to 60 minutes, though intervals vary. The same documentation notes that reloads triggered while the widget's containing app is in the foreground do not count against that budget.

## Background refresh limits across step apps

A watchOS background refresh request cannot guarantee a watch face count that ticks up with every step. Third-party step apps such as Pedometer++ (free, with an optional premium subscription) and Duffy (free, with optional tips) both offer Apple Watch step complications, and Duffy's developer notes in an App Store review reply that update frequency and delay are limitations of the watch operating system.

In [What's new in watchOS 27](https://support.apple.com/guide/watch/whats-new-apdb93ea3872/watchos), Apple lists a Steps complication on Apple Watch Series 12 and Apple Watch Ultra 4, describing it as tracking steps in real time right from the watch face. Apple names only those two models for that complication. If your watch face does not offer Apple's Steps complication, an App Store step complication is another option on a compatible face. For setup, see [How to put a step counter on your Apple Watch face]({{ "/apple-watch-step-counter" | relative_url }}).

If you want a daily step goal ring on a compatible watch face, Tallyfoot is free, with no accounts, ads, or in-app purchases. Because watchOS limits how often complications can refresh, its ring can trail the app between updates, and opening the app updates it right away.
