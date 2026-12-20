#import <AuthenticationServices/AuthenticationServices.h>
#import <React/RCTBridgeModule.h>
#import <UIKit/UIKit.h>

// The system browser returns the callback only to this sign-in session. The app
// does not claim the old client's URL scheme or handle arbitrary incoming URLs.
@interface DroverToolSignIn : NSObject <RCTBridgeModule, ASWebAuthenticationPresentationContextProviding>
@property(nonatomic, strong) ASWebAuthenticationSession *session;
@property(nonatomic, weak) UIWindow *window;
@end

@implementation DroverToolSignIn
RCT_EXPORT_MODULE(DroverToolSignIn)
+ (BOOL)requiresMainQueueSetup { return NO; }

- (ASPresentationAnchor)presentationAnchorForWebAuthenticationSession:(ASWebAuthenticationSession *)session {
  return self.window;
}

RCT_REMAP_METHOD(begin, begin:(NSString *)address
                 resolve:(RCTPromiseResolveBlock)resolve reject:(RCTPromiseRejectBlock)reject) {
  dispatch_async(dispatch_get_main_queue(), ^{
    NSURL *url = [NSURL URLWithString:address];
    if (self.session || ![url.scheme isEqualToString:@"https"] || !url.host.length || url.user || url.password) {
      reject(@"sign_in", @"Cannot start sign-in.", nil);
      return;
    }
    for (UIScene *scene in UIApplication.sharedApplication.connectedScenes) {
      if (scene.activationState == UISceneActivationStateForegroundActive &&
          [scene isKindOfClass:UIWindowScene.class] && ((UIWindowScene *)scene).keyWindow) {
        self.window = ((UIWindowScene *)scene).keyWindow;
        break;
      }
    }
    if (!self.window) {
      reject(@"sign_in", @"Cannot present sign-in.", nil);
      return;
    }
    self.session = [[ASWebAuthenticationSession alloc]
      initWithURL:url callbackURLScheme:@"com.forresttechnologies.drover.client"
      completionHandler:^(NSURL *callback, NSError *error) {
        dispatch_async(dispatch_get_main_queue(), ^{
          self.session = nil;
          self.window = nil;
          if (!error && [callback.host isEqualToString:@"tool-sign-in"]) resolve(callback.absoluteString);
          else reject(@"sign_in", @"Sign-in did not finish.", nil);
        });
      }];
    self.session.presentationContextProvider = self;
    if (![self.session start]) {
      self.session = nil;
      self.window = nil;
      reject(@"sign_in", @"Cannot present sign-in.", nil);
    }
  });
}
@end
