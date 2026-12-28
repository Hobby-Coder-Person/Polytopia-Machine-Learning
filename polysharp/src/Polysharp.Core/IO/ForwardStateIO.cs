using System.Reflection;
using System.Text.Json;
using System.Text.Json.Serialization;
using System.Text.Json.Serialization.Metadata;
using Polysharp.Core.Actions;
using Polysharp.Core.Forward;
using Polysharp.Core.Model;

namespace Polysharp.Core.IO;

/// <summary>Versioned independent-simulator checkpoints, including deferred work and RNG inputs.</summary>
public static class ForwardStateIO
{
    const string Format="polysharp-forward-v1";
    static readonly JsonSerializerOptions Options=CreateOptions();
    static JsonSerializerOptions CreateOptions()
    {
        var resolver=new DefaultJsonTypeInfoResolver();
        resolver.Modifiers.Add(info=>
        {
            if(info.Type==typeof(GameState))
                foreach(var property in info.Properties.Where(p=>p.Name==nameof(GameState.Data)).ToArray()) info.Properties.Remove(property);
            foreach(var property in info.Properties)
                if(property.Set==null && property.Get!=null && !property.PropertyType.IsArray && typeof(System.Collections.IEnumerable).IsAssignableFrom(property.PropertyType) && property.PropertyType!=typeof(string))
                    property.ObjectCreationHandling=JsonObjectCreationHandling.Populate;
        });
        var options=new JsonSerializerOptions {IncludeFields=true,TypeInfoResolver=resolver};
        options.Converters.Add(new ActionConverter());
        return options;
    }
    public static string Save(GameState state)=>JsonSerializer.Serialize(new Checkpoint(Format,state),Options);
    public static GameState Load(string json,GameLogicData data)
    {
        var checkpoint=JsonSerializer.Deserialize<Checkpoint>(json,Options) ?? throw new InvalidDataException("Empty simulator checkpoint");
        if(checkpoint.Format!=Format) throw new InvalidDataException("Unsupported simulator checkpoint format");
        var state=checkpoint.State;
        if(!GameState.SupportedRulesVersions.Contains(state.RulesVersion) || state.Width<=0 || state.Height<=0 || state.Grid.Length!=state.Width*state.Height)
            throw new InvalidDataException("Checkpoint rules or grid dimensions do not match this simulator");
        state.Data=data;
        return state;
    }
    sealed record Checkpoint(string Format,GameState State);
    sealed class ActionConverter:JsonConverter<GameAction>
    {
        static readonly Dictionary<string,Type> Types=typeof(GameAction).Assembly.GetTypes()
            .Where(t=>!t.IsAbstract && typeof(GameAction).IsAssignableFrom(t)).ToDictionary(t=>t.Name);
        public override GameAction Read(ref Utf8JsonReader reader,Type type,JsonSerializerOptions options)
        {
            using var document=JsonDocument.ParseValue(ref reader);var root=document.RootElement;
            if(!Types.TryGetValue(root.GetProperty("class").GetString()!,out var implementation)) throw new InvalidDataException("Unknown checkpoint action");
            var name=root.GetProperty("name").GetString()!;
            var action=implementation==typeof(CoordinatesAction)?new CoordinatesAction(name):
                implementation==typeof(OpponentAction)?new OpponentAction(name):
                implementation==typeof(TaskAction)?new TaskAction(name):
                implementation==typeof(UnmodelledAction)?new UnmodelledAction(name):
                (GameAction)Activator.CreateInstance(implementation)!;
            var fields=root.GetProperty("fields");
            foreach(var field in implementation.GetFields(BindingFlags.Public|BindingFlags.Instance))
                if(fields.TryGetProperty(field.Name,out var value)) field.SetValue(action,JsonSerializer.Deserialize(value,field.FieldType,options));
            return action;
        }
        public override void Write(Utf8JsonWriter writer,GameAction value,JsonSerializerOptions options)
        {
            writer.WriteStartObject();writer.WriteString("class",value.GetType().Name);writer.WriteString("name",value.TypeName);
            writer.WriteStartObject("fields");
            foreach(var field in value.GetType().GetFields(BindingFlags.Public|BindingFlags.Instance))
            {
                writer.WritePropertyName(field.Name);JsonSerializer.Serialize(writer,field.GetValue(value),field.FieldType,options);
            }
            writer.WriteEndObject();writer.WriteEndObject();
        }
    }
}
