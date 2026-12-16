<?php
use BookStack\Api\ApiToken;
use BookStack\Users\Models\User;
use Illuminate\Support\Facades\Hash;
require '/bookstack/vendor/autoload.php';
$app = require '/bookstack/bootstrap/app.php';
$kernel = $app->make(Illuminate\Contracts\Console\Kernel::class);
$kernel->bootstrap();
$email = 'flowci@example.org';
if (!User::where('email', $email)->exists()) {
    if ($kernel->call('bookstack:create-admin', [
        '--initial' => true, '--email' => $email, '--name' => 'FlowCI',
        '--password' => getenv('BOOK_PASS'), '--no-interaction' => true
    ]) !== 0) {
        throw new RuntimeException('BookStack admin setup failed');
    }
}
$user = User::where('email', $email)->firstOrFail();
ApiToken::unguard();
ApiToken::firstOrCreate(['token_id' => getenv('BOOK_ID')], [
    'name'=>'FlowCI', 'user_id'=>$user->id, 'secret'=>Hash::make(getenv('BOOK_SECRET')),
    'expires_at'=>now()->addYears(5)
]);
