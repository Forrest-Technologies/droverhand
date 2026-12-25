#import "Keychain.h"
#import "UpgradeSession.h"
#import <React/RCTBridgeModule.h>
#import <React/RCTEventEmitter.h>
#import <UIKit/UIKit.h>

static UITextView *ComposerField(UIView *root, BOOL focused);

@interface DroverModule : RCTEventEmitter <RCTBridgeModule>
@end

static __weak DroverModule *module;

@implementation DroverModule
RCT_EXPORT_MODULE(Drover)
+ (BOOL)requiresMainQueueSetup { return NO; }
- (NSArray *)supportedEvents { return @[ @"composerReturn", @"composerChoice" ]; }
- (void)startObserving { module = self; }
- (void)stopObserving { module = nil; }

RCT_REMAP_METHOD(appBuild, appBuildWithResolver:(RCTPromiseResolveBlock)resolve
                 rejecter:(RCTPromiseRejectBlock)reject)
{
  NSDictionary *info = NSBundle.mainBundle.infoDictionary;
  resolve(@{ @"version": info[@"CFBundleShortVersionString"] ?: @"",
             @"build": info[@"CFBundleVersion"] ?: @"" });
}

RCT_REMAP_METHOD(thirdPartyNotices, thirdPartyNoticesWithResolver:(RCTPromiseResolveBlock)resolve
                 rejecter:(RCTPromiseRejectBlock)reject)
{
  NSURL *file = [NSBundle.mainBundle URLForResource:@"THIRD-PARTY-NOTICES" withExtension:@"txt"];
  NSString *text = file ? [NSString stringWithContentsOfURL:file encoding:NSUTF8StringEncoding error:nil] : nil;
  if (text.length) resolve(text);
  else reject(@"notices", @"Couldn’t read the bundled notices.", nil);
}

static BOOL composerList;

RCT_EXPORT_METHOD(setComposerList:(BOOL)open)
{
  dispatch_async(dispatch_get_main_queue(), ^{
    composerList = open;
    [UIMenuSystem.mainSystem setNeedsRebuild];
  });
}

#if TARGET_OS_MACCATALYST
static NSString *sendShortcut = @"Button";

RCT_EXPORT_METHOD(setSendShortcut:(NSString *)shortcut)
{
  dispatch_async(dispatch_get_main_queue(), ^{
    sendShortcut = [shortcut copy];
    [UIMenuSystem.mainSystem setNeedsRebuild];
  });
}
#endif

RCT_REMAP_METHOD(copyText, copyText:(NSString *)text
                 resolve:(RCTPromiseResolveBlock)resolve reject:(RCTPromiseRejectBlock)reject)
{
  dispatch_async(dispatch_get_main_queue(), ^{
    UIPasteboard *board = [UIPasteboard generalPasteboard];
    if (!board || !text.length) {
      reject(@"clipboard", @"Clipboard unavailable.", nil);
      return;
    }
    [board setItems:@[ @{ @"public.utf8-plain-text" : text } ]
            options:@{
              UIPasteboardOptionLocalOnly : @YES,
              UIPasteboardOptionExpirationDate : [NSDate dateWithTimeIntervalSinceNow:300]
            }];
    resolve(nil);
  });
}

RCT_EXPORT_METHOD(revealComposerCaret)
{
  dispatch_async(dispatch_get_main_queue(), ^{
    for (UIScene *scene in UIApplication.sharedApplication.connectedScenes) {
      if (scene.activationState != UISceneActivationStateForegroundActive ||
          ![scene isKindOfClass:UIWindowScene.class]) continue;
      UIWindow *window = ((UIWindowScene *)scene).keyWindow;
      UITextView *field = ComposerField(window, YES);
      if (!field || field.tracking || field.decelerating || !field.selectedTextRange.isEmpty) continue;
      [field layoutIfNeeded];
      [field scrollRangeToVisible:field.selectedRange];
    }
  });
}

RCT_EXPORT_METHOD(setSystemBarStyle:(BOOL)light)
{
  dispatch_async(dispatch_get_main_queue(), ^{
    UIApplication.sharedApplication.statusBarStyle = light ? UIStatusBarStyleDarkContent : UIStatusBarStyleLightContent;
  });
}

RCT_REMAP_METHOD(secureStatus, secureStatusWithResolver:(RCTPromiseResolveBlock)resolve
                 rejecter:(RCTPromiseRejectBlock)reject)
{
  resolve([DroverKeychain status]);
}

RCT_REMAP_METHOD(secureGet, secureGet:(NSString *)key
                 resolve:(RCTPromiseResolveBlock)resolve reject:(RCTPromiseRejectBlock)reject)
{
  NSError *error = nil;
  NSString *value = [DroverKeychain get:key error:&error];
  if (error) reject(@"secure", error.localizedDescription, error);
  else if ([key isEqualToString:DroverUpgradeOriginKey]) {
#if TARGET_OS_MACCATALYST
    resolve(value);
#else
    resolve([DroverUpgradeSession restoredOrigin:value]);
#endif
  } else resolve(value);
}

RCT_REMAP_METHOD(secureSet, secureSet:(NSString *)key value:(NSString *)value
                 resolve:(RCTPromiseResolveBlock)resolve reject:(RCTPromiseRejectBlock)reject)
{
  NSError *error = nil;
  if (![DroverKeychain set:key value:value error:&error]) reject(@"secure", error.localizedDescription, error);
  else {
#if !TARGET_OS_MACCATALYST
    [DroverUpgradeSession noteModernWrite:key];
#endif
    resolve(nil);
  }
}

RCT_REMAP_METHOD(secureRemove, secureRemove:(NSString *)key
                 resolve:(RCTPromiseResolveBlock)resolve reject:(RCTPromiseRejectBlock)reject)
{
  NSError *error = nil;
  if (![DroverKeychain remove:key error:&error]) reject(@"secure", error.localizedDescription, error);
  else {
#if !TARGET_OS_MACCATALYST
    [DroverUpgradeSession noteModernRemove:key];
#endif
    resolve(nil);
  }
}

RCT_REMAP_METHOD(secureClearPrefix, secureClearPrefix:(NSString *)prefix
                 resolve:(RCTPromiseResolveBlock)resolve reject:(RCTPromiseRejectBlock)reject)
{
  NSError *error = nil;
  if (![DroverKeychain clearPrefix:prefix error:&error]) reject(@"secure", error.localizedDescription, error);
  else {
#if !TARGET_OS_MACCATALYST
    [DroverUpgradeSession noteModernClearPrefix:prefix];
#endif
    resolve(nil);
  }
}
@end

static UITextView *ComposerField(UIView *root, BOOL focused) {
  if ([root isKindOfClass:UITextView.class]) {
    UITextView *field = (UITextView *)root;
    if (focused && (!field.isFirstResponder || field.markedTextRange)) return nil;
    for (UIView *view = field; view; view = view.superview) {
      if ([view.accessibilityIdentifier isEqualToString:@"chat-composer"]) return field;
    }
  }
  for (UIView *child in root.subviews) {
    UITextView *field = ComposerField(child, focused);
    if (field) return field;
  }
  return nil;
}

extern "C" BOOL DroverComposerList(void) {
  return composerList && module != nil;
}

extern "C" void DroverComposerChoice(NSString *key) {
  [module sendEventWithName:@"composerChoice" body:key];
}

extern "C" void DroverSendComposerReturn(NSString *text) {
  [module sendEventWithName:@"composerReturn" body:text];
}

extern "C" UITextView *DroverComposerField(UIView *root, BOOL focused) {
  return ComposerField(root, focused);
}

extern "C" BOOL DroverSendModifier(UIKeyModifierFlags flags) {
#if TARGET_OS_MACCATALYST
  if ([sendShortcut isEqualToString:@"Button"]) return NO;
  BOOL plain = [sendShortcut isEqualToString:@"Plain"];
  if (!flags) return plain || [sendShortcut isEqualToString:@"Enter"];
  if (plain) return NO;
#endif
  return flags == UIKeyModifierCommand || flags == UIKeyModifierControl;
}

extern "C" BOOL DroverLineModifier(UIKeyModifierFlags flags) {
#if TARGET_OS_MACCATALYST
  return [sendShortcut isEqualToString:@"Plain"] &&
      (flags == UIKeyModifierCommand || flags == UIKeyModifierControl);
#else
  (void)flags; // Only Mac Catalyst uses a modifier to insert a line.
  return NO;
#endif
}
