#import <Cocoa/Cocoa.h>

static int run(NSString *exe, NSArray *args) {
    NSTask *task = [[NSTask alloc] init];
    task.executableURL = [NSURL fileURLWithPath:exe];
    task.arguments = args;
    if (![task launchAndReturnError:nil]) return -1;
    [task waitUntilExit];
    return task.terminationStatus;
}

int main(void) {
    @autoreleasepool {
        NSBundle *bundle = NSBundle.mainBundle;
        NSString *profile = [bundle.bundlePath.stringByDeletingLastPathComponent stringByAppendingPathComponent:@".flowci-profile"];
        NSString *tmp = [NSTemporaryDirectory() stringByAppendingPathComponent:NSUUID.UUID.UUIDString];
        NSFileManager *fm = NSFileManager.defaultManager;
#if __arm64__
        NSString *archive = @"mac-arm64";
#else
        NSString *archive = @"mac-x86_64";
#endif
        BOOL ok = [fm createDirectoryAtPath:tmp withIntermediateDirectories:NO attributes:@{NSFilePosixPermissions:@0700} error:nil]
            && [fm isReadableFileAtPath:profile]
            && run(@"/usr/bin/tar", @[@"-xzf", [bundle pathForResource:archive ofType:@"tgz"], @"-C", tmp]) == 0
            && run([tmp stringByAppendingPathComponent:@"python/bin/python3.12"],
                   @[@"-I", @"-B", [bundle pathForResource:@"wizard" ofType:@"py"], profile]) == 0;
        [fm removeItemAtPath:tmp error:nil];
        if (!ok) {
            [NSApplication sharedApplication];
            NSAlert *alert = [[NSAlert alloc] init];
            alert.messageText = @"Не удалось открыть мастер FlowCI";
            alert.informativeText = @"Запустите приложение прямо из образа DMG. Если ошибка повторится, скачайте установщик заново.";
            [NSApp activateIgnoringOtherApps:YES];
            [alert runModal];
        }
        return ok ? 0 : 1;
    }
}
