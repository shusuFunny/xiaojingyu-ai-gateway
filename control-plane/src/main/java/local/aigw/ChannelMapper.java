// 渠道控制器通过这个 MyBatis 接口向数据库取渠道列表。
// 看 channels 的 activeOnly 参数，就能区分管理列表与供引擎选路的列表。
package local.aigw;

import java.util.List;
import java.util.Map;
import org.apache.ibatis.annotations.Mapper;
import org.apache.ibatis.annotations.Param;
import org.apache.ibatis.annotations.Select;

@Mapper
interface ChannelMapper {
  // 管理端可取全部记录，运行时快照只取启用项；两种列表都按编号排序。
  @Select("SELECT * FROM channels WHERE (#{activeOnly} = false OR enabled = true) ORDER BY id")
  List<Map<String, Object>> channels(@Param("activeOnly") boolean activeOnly);
}
