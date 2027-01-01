#import "Push/DroverPush.h"
#import <React_RCTAppDelegate/RCTDefaultReactNativeFactoryDelegate.h>
#import <React_RCTAppDelegate/RCTDependencyProvider.h>
#import <React_RCTAppDelegate/RCTReactNativeFactory.h>
#import <UIKit/UIKit.h>
#import <UserNotifications/UserNotifications.h>

#ifdef DROVER_RUN_STATUS
#import "DroverRun-Swift.h"
#endif

#ifdef __cplusplus
extern "C" {
#endif
UITextView *DroverComposerField(UIView *root, BOOL focused);
void DroverSendComposerReturn(NSString *text);
BOOL DroverComposerList(void);
void DroverComposerChoice(NSString *key);
BOOL DroverSendModifier(UIKeyModifierFlags flags);
BOOL DroverLineModifier(UIKeyModifierFlags flags);
#ifdef __cplusplus
}
#endif

@interface DroverProviders : NSObject <RCTDependencyProvider>
@end
@implementation DroverProviders
- (NSArray *)imageURLLoaderClassNames { return @[]; }
- (NSArray *)imageDataDecoderClassNames { return @[]; }
- (NSArray *)URLRequestHandlerClassNames { return @[]; }
- (NSArray *)unstableModulesRequiringMainQueueSetup { return @[]; }
- (NSDictionary *)thirdPartyFabricComponents { return @{}; }
- (NSDictionary *)moduleProviders { return @{}; }
@end

@interface DroverDelegate : RCTDefaultReactNativeFactoryDelegate
@end
@implementation DroverDelegate
- (void)setRootView:(UIView *)root toRootViewController:(UIViewController *)controller {
  UIView *host = controller.view;
  host.keyboardLayoutGuide.usesBottomSafeArea = NO;
  root.translatesAutoresizingMaskIntoConstraints = NO;
  [host addSubview:root];
  [NSLayoutConstraint activateConstraints:@[
    [root.leadingAnchor constraintEqualToAnchor:host.leadingAnchor],
    [root.trailingAnchor constraintEqualToAnchor:host.trailingAnchor],
    [root.topAnchor constraintEqualToAnchor:host.topAnchor],
    [root.bottomAnchor constraintEqualToAnchor:host.keyboardLayoutGuide.topAnchor],
  ]];
}
- (NSURL *)bundleURL {
  return [NSBundle.mainBundle URLForResource:@"main" withExtension:@"jsbundle"];
}
@end

@interface DroverWindow : UIWindow
@end
@implementation DroverWindow
// Plain text views can decline image-only paste before consulting their paste delegate.
// Handle that action further up the responder chain, only for the active composer.
- (BOOL)canPerformAction:(SEL)action withSender:(id)sender {
  if (action == @selector(paste:)) {
    UITextView *field = DroverComposerField(self, YES);
    return field.editable && field.pasteDelegate && UIPasteboard.generalPasteboard.hasImages;
  }
  return [super canPerformAction:action withSender:sender];
}

- (void)paste:(id)sender {
  UITextView *field = DroverComposerField(self, YES);
  if (field.editable && field.pasteDelegate)
    [field pasteItemProviders:UIPasteboard.generalPasteboard.itemProviders];
}

- (NSArray<UIKeyCommand *> *)keyCommands {
  NSMutableArray *keys = [NSMutableArray array];
#if TARGET_OS_MACCATALYST
  for (NSString *input in @[ @"=", @"+", @"-", @"0" ]) {
    UIKeyCommand *key = [UIKeyCommand keyCommandWithInput:input
                                            modifierFlags:UIKeyModifierCommand
                                                   action:@selector(zoomWorkspace:)];
    key.discoverabilityTitle = [input isEqualToString:@"0"] ? @"Actual size" :
        [input isEqualToString:@"-"] ? @"Zoom out" : @"Zoom in";
    key.wantsPriorityOverSystemBehavior = YES;
    [keys addObject:key];
  }
#endif
  if (DroverComposerField(self, YES)) {
    if (DroverComposerList()) {
      for (NSString *input in @[ UIKeyInputUpArrow, UIKeyInputDownArrow, UIKeyInputEscape, @"\t", @"\r" ]) {
        UIKeyCommand *key = [UIKeyCommand keyCommandWithInput:input modifierFlags:0 action:@selector(chooseReference:)];
        key.wantsPriorityOverSystemBehavior = YES;
        [keys addObject:key];
      }
    }
    for (NSNumber *modifier in @[ @0, @(UIKeyModifierCommand), @(UIKeyModifierControl) ]) {
      if (DroverComposerList() && !modifier.unsignedIntegerValue) continue;
      BOOL line = DroverLineModifier(modifier.unsignedIntegerValue);
      if (!line && !DroverSendModifier(modifier.unsignedIntegerValue)) continue;
      UIKeyCommand *key = [UIKeyCommand keyCommandWithInput:@"\r"
                                              modifierFlags:modifier.unsignedIntegerValue
                                                     action:line ? @selector(startLine:) : @selector(sendDraft:)];
      key.discoverabilityTitle = line ? @"New line" : @"Send message";
      key.wantsPriorityOverSystemBehavior = YES;
      [keys addObject:key];
    }
  }
  return [[keys copy] arrayByAddingObjectsFromArray:[super keyCommands] ?: @[]];
}
#if TARGET_OS_MACCATALYST
- (void)zoomWorkspace:(UIKeyCommand *)key {
  NSUserDefaults *defaults = NSUserDefaults.standardUserDefaults;
  NSString *setting = @"DroverWorkspaceZoom";
  NSInteger step = [defaults integerForKey:setting];
  step = [key.input isEqualToString:@"0"] ? 0 : step + ([key.input isEqualToString:@"-"] ? -1 : 1);
  step = MIN(5, MAX(-2, step));
  [defaults setInteger:step forKey:setting];
  UIAccessibilityPostNotification(UIAccessibilityAnnouncementNotification,
      [NSString stringWithFormat:@"Zoom %ld percent", (long)(100 + step * 10)]);
}
#endif
- (void)chooseReference:(UIKeyCommand *)key {
  if (!DroverComposerList() || !DroverComposerField(self, YES).editable) return;
  NSDictionary *names = @{ UIKeyInputUpArrow: @"ArrowUp", UIKeyInputDownArrow: @"ArrowDown",
                           UIKeyInputEscape: @"Escape", @"\t": @"Tab", @"\r": @"Enter" };
  NSString *name = names[key.input];
  if (name) DroverComposerChoice(name);
}
- (void)sendDraft:(UIKeyCommand *)key {
  UITextView *field = DroverComposerField(self, YES);
  if (!field || !field.editable || ![key.input isEqualToString:@"\r"] ||
      !DroverSendModifier(key.modifierFlags)) return;
  DroverSendComposerReturn(field.text);
}
- (void)startLine:(UIKeyCommand *)key {
  UITextView *field = DroverComposerField(self, YES);
  if (field.editable && DroverLineModifier(key.modifierFlags)) [field insertText:@"\n"];
}
@end

static BOOL containsPrivateInput(UIView *view) {
  if ([view.accessibilityIdentifier isEqualToString:@"private-input"]) return YES;
  for (UIView *child in view.subviews) {
    if (containsPrivateInput(child)) return YES;
  }
  return NO;
}

@interface DroverScene : UIResponder <UIWindowSceneDelegate>
@property(nonatomic, strong) UIWindow *window;
@property(nonatomic, strong) UIView *privacyCover;
@property(nonatomic, strong) DroverDelegate *delegate;
@property(nonatomic, strong) RCTReactNativeFactory *factory;
@end
@implementation DroverScene
- (void)sceneWillResignActive:(UIScene *)scene {
  if (self.privacyCover || !containsPrivateInput(self.window)) return;
  UIView *cover = [[UIView alloc] initWithFrame:self.window.bounds];
  cover.autoresizingMask = UIViewAutoresizingFlexibleWidth | UIViewAutoresizingFlexibleHeight;
  cover.backgroundColor = UIColor.systemBackgroundColor;
  [self.window addSubview:cover];
  self.privacyCover = cover;
}
- (void)sceneDidBecomeActive:(UIScene *)scene {
  [self.privacyCover removeFromSuperview];
  self.privacyCover = nil;
}
- (void)scene:(UIScene *)scene willConnectToSession:(UISceneSession *)session options:(UISceneConnectionOptions *)options {
  (void)scene;
  (void)session;
  UNNotificationResponse *response = options.notificationResponse;
  if ([response.notification.request.trigger isKindOfClass:[UNPushNotificationTrigger class]]) {
    DroverPushDidReceive(response.notification.request.content.userInfo);
  }
  self.window = [[DroverWindow alloc] initWithWindowScene:(UIWindowScene *)scene];
  self.delegate = [DroverDelegate new];
  self.delegate.dependencyProvider = [DroverProviders new];
  self.factory = [[RCTReactNativeFactory alloc] initWithDelegate:self.delegate];
  [self.factory startReactNativeWithModuleName:@"Drover" inWindow:self.window connectionOptions:options];
}
@end

@interface DroverAppDelegate : UIResponder <UIApplicationDelegate>
@end
@implementation DroverAppDelegate
- (UISceneConfiguration *)application:(UIApplication *)application
configurationForConnectingSceneSession:(UISceneSession *)session
                              options:(UISceneConnectionOptions *)options {
  UISceneConfiguration *configuration = [[UISceneConfiguration alloc] initWithName:@"Drover" sessionRole:session.role];
  configuration.delegateClass = [DroverScene class];
  return configuration;
}
- (BOOL)application:(UIApplication *)application didFinishLaunchingWithOptions:(NSDictionary *)launchOptions {
  (void)application;
  (void)launchOptions;
#ifdef DROVER_RUN_STATUS
  [DroverRunController.shared clear:^{}];
#endif
  DroverPushInstallNotificationDelegate();
  return YES;
}
- (void)application:(UIApplication *)application didRegisterForRemoteNotificationsWithDeviceToken:(NSData *)deviceToken {
  (void)application;
  DroverPushDidRegister(deviceToken);
}
- (void)application:(UIApplication *)application didFailToRegisterForRemoteNotificationsWithError:(NSError *)error {
  (void)application;
  DroverPushDidFail(error);
}
@end
