#nullable disable

namespace Drover.Data.Migrations;

/// <summary>
/// Removes every Claude plan sign-in kept before the Claude runner. Such a sign-in kept the provider's own access and
/// refresh tokens in the vault. A Claude plan sign-in now keeps only the id of a profile in the runner, so none of the
/// old ones can be used again, and the tokens they hold must not stay on the server. Each sign-in row goes with its
/// secret, and the person is asked to sign in with their plan again. A sign-in made after this migration names a
/// profile and is never touched by it. Data only.
/// </summary>
[DbContext(typeof(DroverDbContext))]
[Migration("20261208170000_ForgetClaudePlanTokens")]
public partial class ForgetClaudePlanTokens : Migration
{
    #region Public Methods

    protected override void Up(MigrationBuilder migrationBuilder)
    {
        // The policies apply to the tables' owner too, and a migration runs with no tenant, so it would see no row: the
        // owner reads past them for these statements, and they are forced again before the migration's transaction
        // commits. Every secret removed is the one its own sign-in row names, in that row's own space.
        migrationBuilder.Sql(
            """
            ALTER TABLE model_connections NO FORCE ROW LEVEL SECURITY;
            ALTER TABLE model_connection_credentials NO FORCE ROW LEVEL SECURITY;
            ALTER TABLE secrets NO FORCE ROW LEVEL SECURITY;

            CREATE TEMPORARY TABLE claude_plan_sign_ins ON COMMIT DROP AS
            SELECT credential.id, credential.space_id, credential.secret_id
            FROM model_connection_credentials AS credential
            JOIN model_connections AS connection
              ON connection.space_id = credential.space_id AND connection.id = credential.model_connection_id
            WHERE connection.kind = 'anthropic_signin';

            DELETE FROM model_connection_credentials AS credential
            USING claude_plan_sign_ins AS old
            WHERE credential.space_id = old.space_id AND credential.id = old.id;

            DELETE FROM secrets AS secret
            USING claude_plan_sign_ins AS old
            WHERE secret.space_id = old.space_id AND secret.id = old.secret_id;

            ALTER TABLE secrets FORCE ROW LEVEL SECURITY;
            ALTER TABLE model_connection_credentials FORCE ROW LEVEL SECURITY;
            ALTER TABLE model_connections FORCE ROW LEVEL SECURITY;
            """);
    }

    protected override void Down(MigrationBuilder migrationBuilder)
    {
        // Nothing to undo: the tokens are gone, and they could not be used any more.
    }

    #endregion
}
