#import <Cocoa/Cocoa.h>
#import <WebKit/WebKit.h>

// The Linux server personalizes a file beside the signed app. Finder can run
// a downloaded app from a temporary location without its neighbouring files.
static NSString *profilePath(void) {
    NSString *name = @".flowci-profile";
    NSString *folder = NSBundle.mainBundle.bundlePath.stringByDeletingLastPathComponent;
    NSString *path = [folder stringByAppendingPathComponent:name];
    if ([NSFileManager.defaultManager isReadableFileAtPath:path]) return path;
    NSOpenPanel *panel = NSOpenPanel.openPanel;
    panel.directoryURL = [NSURL fileURLWithPath:@"/Volumes"];
    panel.message = @"Выберите приложение FlowCI на диске установщика, чтобы прочитать профиль рядом с ним.";
    panel.prompt = @"Выбрать";
    if (panel.runModal != NSModalResponseOK) return nil;
    return [panel.URL.path.stringByDeletingLastPathComponent stringByAppendingPathComponent:name];
}

@interface Setup : NSObject <NSApplicationDelegate, NSWindowDelegate, WKNavigationDelegate>
@property(strong) NSWindow *window;
@property(strong) WKWebView *view;
@property(strong) NSTask *task;
@property(copy) NSString *temp;
@property(copy) NSURL *startURL;
@property BOOL closing;
@end

@implementation Setup
- (void)fail:(NSString *)message {
    NSAlert *alert = [[NSAlert alloc] init];
    alert.messageText = @"Не удалось открыть мастер FlowCI";
    alert.informativeText = message;
    [alert runModal];
    [NSApp terminate:nil];
}

- (void)applicationDidFinishLaunching:(NSNotification *)note {
    [NSApp activateIgnoringOtherApps:YES];
    NSMenu *menu = [[NSMenu alloc] init];
    NSMenu *app = [[NSMenu alloc] init];
    [app addItemWithTitle:@"Завершить FlowCI" action:@selector(terminate:) keyEquivalent:@"q"];
    [menu addItemWithTitle:@"FlowCI" action:nil keyEquivalent:@""].submenu = app;
    NSMenu *edit = [[NSMenu alloc] initWithTitle:@"Правка"];
    [edit addItemWithTitle:@"Вырезать" action:@selector(cut:) keyEquivalent:@"x"];
    [edit addItemWithTitle:@"Копировать" action:@selector(copy:) keyEquivalent:@"c"];
    [edit addItemWithTitle:@"Вставить" action:@selector(paste:) keyEquivalent:@"v"];
    [edit addItemWithTitle:@"Выбрать всё" action:@selector(selectAll:) keyEquivalent:@"a"];
    [menu addItemWithTitle:@"Правка" action:nil keyEquivalent:@""].submenu = edit;
    NSApp.mainMenu = menu;
    NSString *profile = profilePath();
    if (!profile) { [NSApp terminate:nil]; return; }
    NSFileManager *fm = NSFileManager.defaultManager;
    if (![fm isReadableFileAtPath:profile]) {
        [self fail:@"На выбранном диске нет профиля. Откройте скачанный образ и дважды нажмите FlowCI внутри него."];
        return;
    }
    self.temp = [NSTemporaryDirectory() stringByAppendingPathComponent:NSUUID.UUID.UUIDString];
    if (![fm createDirectoryAtPath:self.temp withIntermediateDirectories:NO
                        attributes:@{NSFilePosixPermissions:@0700} error:NULL]) {
        [self fail:@"Не удалось создать временную папку. Проверьте права и свободное место."];
        return;
    }
    self.window = [[NSWindow alloc] initWithContentRect:NSMakeRect(0,0,660,730)
        styleMask:NSWindowStyleMaskTitled | NSWindowStyleMaskClosable | NSWindowStyleMaskResizable | NSWindowStyleMaskMiniaturizable
        backing:NSBackingStoreBuffered defer:NO];
    self.window.title = @"Подготовка FlowCI…";
    self.window.releasedWhenClosed = NO;
    self.window.delegate = self;
    self.window.contentMinSize = NSMakeSize(350,380);
    [self.window center];
    NSProgressIndicator *spinner = [[NSProgressIndicator alloc] initWithFrame:NSMakeRect(314,349,32,32)];
    spinner.style = NSProgressIndicatorStyleSpinning;
    spinner.autoresizingMask = NSViewMinXMargin|NSViewMaxXMargin|NSViewMinYMargin|NSViewMaxYMargin;
    [self.window.contentView addSubview:spinner];
    [spinner startAnimation:nil];
    [self.window makeKeyAndOrderFront:nil];
#if __arm64__
    NSString *archive = @"mac-arm64";
#else
    NSString *archive = @"mac-x86_64";
#endif
    self.task = [[NSTask alloc] init];
    self.task.executableURL = [NSURL fileURLWithPath:@"/usr/bin/tar"];
    self.task.arguments = @[@"-xzf", [NSBundle.mainBundle pathForResource:archive ofType:@"tgz"], @"-C", self.temp];
    __weak Setup *owner = self;
    self.task.terminationHandler = ^(NSTask *task) {
        Setup *self = owner;
        dispatch_async(dispatch_get_main_queue(), ^{
            if (self.closing) { [NSApp replyToApplicationShouldTerminate:YES]; return; }
            if (task.terminationStatus) { [self fail:@"Не удалось распаковать Python. Проверьте свободное место на диске."]; return; }
            [self startWizard:profile];
        });
    };
    if (![self.task launchAndReturnError:NULL]) [self fail:@"Не удалось запустить распаковку. Откройте исходный образ FlowCI."];
}

- (void)startWizard:(NSString *)profile {
    NSPipe *pipe = NSPipe.pipe;
    self.task = [[NSTask alloc] init];
    self.task.executableURL = [NSURL fileURLWithPath:[self.temp stringByAppendingPathComponent:@"python/bin/python3.12"]];
    self.task.arguments = @[@"-I", @"-B", [NSBundle.mainBundle pathForResource:@"wizard" ofType:@"py"], profile, @"--embedded"];
    self.task.standardOutput = pipe;
    __weak Setup *owner = self;
    self.task.terminationHandler = ^(NSTask *task) {
        Setup *self = owner;
        dispatch_async(dispatch_get_main_queue(), ^{
            if (self.closing) { [NSApp replyToApplicationShouldTerminate:YES]; return; }
            if (task.terminationStatus == 2) { [self fail:@"Время настройки истекло. Откройте FlowCI ещё раз."]; return; }
            if (task.terminationStatus) [self fail:@"Проверьте профиль и скачайте новый установщик из раздела «Агенты ИИ»."];
        });
    };
    NSError *error = nil;
    if (![self.task launchAndReturnError:&error]) { [self fail:error.localizedDescription]; return; }
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
        NSData *bytes = pipe.fileHandleForReading.availableData;
        if (!bytes.length) return;
        NSString *text = [[NSString alloc] initWithData:bytes encoding:NSUTF8StringEncoding];
        NSURL *url = [NSURL URLWithString:[text stringByTrimmingCharactersInSet:NSCharacterSet.whitespaceAndNewlineCharacterSet]];
        dispatch_async(dispatch_get_main_queue(), ^{
            if (self.closing) return;
            if (![url.host isEqual:@"127.0.0.1"] || ![url.scheme isEqual:@"http"] || !url.port) {
                [self fail:@"Не удалось открыть локальную страницу настройки."];
                return;
            }
            self.startURL = url;
            WKWebViewConfiguration *config = [[WKWebViewConfiguration alloc] init];
            config.websiteDataStore = WKWebsiteDataStore.nonPersistentDataStore;
            config.defaultWebpagePreferences.allowsContentJavaScript = NO;
            self.view = [[WKWebView alloc] initWithFrame:self.window.contentView.bounds configuration:config];
            self.view.navigationDelegate = self;
            self.window.title = @"Подключение агента · FlowCI";
            self.window.contentView = self.view;
            [self.view loadRequest:[NSURLRequest requestWithURL:url]];
        });
    });
}

- (void)webView:(WKWebView *)webView decidePolicyForNavigationAction:(WKNavigationAction *)action
    decisionHandler:(void (^)(WKNavigationActionPolicy))decision {
    decision([action.request.URL isEqual:self.startURL] ? WKNavigationActionPolicyAllow : WKNavigationActionPolicyCancel);
}
- (void)webView:(WKWebView *)webView didFinishNavigation:(WKNavigation *)navigation {
    if (webView.title.length) self.window.title = webView.title;
}
- (void)webView:(WKWebView *)webView didFailProvisionalNavigation:(WKNavigation *)navigation withError:(NSError *)error {
    if (!self.closing && error.code != NSURLErrorCancelled) [self fail:@"Соединение с мастером прервано. Откройте FlowCI из образа ещё раз."];
}
- (BOOL)applicationShouldTerminateAfterLastWindowClosed:(NSApplication *)app { return YES; }
- (NSApplicationTerminateReply)applicationShouldTerminate:(NSApplication *)app {
    if (!self.task.running) return NSTerminateNow;
    self.closing = YES;
    [self.task terminate];
    return NSTerminateLater;
}
- (void)applicationWillTerminate:(NSNotification *)note {
    if (self.temp) [NSFileManager.defaultManager removeItemAtPath:self.temp error:NULL];
}
@end

int main(void) {
    @autoreleasepool {
        NSApplication *app = NSApplication.sharedApplication;
        __attribute__((objc_precise_lifetime)) Setup *setup = [[Setup alloc] init];
        app.delegate = setup;
        [app setActivationPolicy:NSApplicationActivationPolicyRegular];
        [app run];
    }
    return 0;
}
